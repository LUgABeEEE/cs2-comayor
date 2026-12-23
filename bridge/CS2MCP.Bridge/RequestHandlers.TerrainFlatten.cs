using System;
using Colossal.Mathematics;
using Game;
using Game.Prefabs;
using Game.Simulation;
using Game.Tools;
using Unity.Collections;
using Unity.Entities;
using Unity.Mathematics;
using UnityEngine;

namespace CS2MCP
{
    /// <summary>
    /// Experimental terrain flattening through the same GPU brush path the vanilla
    /// Landscaping tool uses (TerrainSystem.ApplyBrush with a TerraformingPrefab of
    /// type Level, target Height). No heightmap memory is touched directly.
    /// One brush dab is dispatched per UIUpdate frame; the request completes when the
    /// configured frame budget is spent and the readback center height is reported.
    /// </summary>
    public sealed partial class RequestHandlers
    {
        private BridgeRequest m_TerrainRequest;
        private float m_TerrainX, m_TerrainZ, m_TerrainRadius, m_TerrainTargetHeight;
        private float m_TerrainStrength = 8f;
        private int m_TerrainFramesTotal = 24;
        private int m_TerrainFrame;
        private Entity m_TerrainPrefabEntity;
        private Texture m_TerrainTexture;
        private float m_TerrainStartHeight;

        private bool TryFindTerrainPrefab(TerraformingType type, TerraformingTarget target, out Entity entity)
        {
            entity = Entity.Null;
            PrefabSystem prefabSystem = World.GetExistingSystemManaged<PrefabSystem>();
            EntityQuery query = EntityManager.CreateEntityQuery(
                ComponentType.ReadOnly<PrefabData>(),
                ComponentType.ReadOnly<TerraformingData>());
            using (NativeArray<Entity> entities = query.ToEntityArray(Allocator.Temp))
            {
                foreach (Entity e in entities)
                {
                    TerraformingPrefab prefab = null;
                    try { prefab = prefabSystem.GetPrefab<TerraformingPrefab>(e); } catch { }
                    if (prefab == null || prefab.m_Type != type || prefab.m_Target != target) continue;
                    entity = e;
                    return true;
                }
            }
            return false;
        }

        private BridgeResponse HandleTerrainFlatten(BridgeRequest request)
        {
            if (!TryGetCity(out _, out BridgeResponse error))
            {
                return error;
            }
            if (m_TerrainRequest != null)
            {
                return BridgeResponse.Error(409, "a terrain flatten job is already running; wait for it to finish");
            }
            if (!request.TryGetFloat("x", out float x) || !request.TryGetFloat("z", out float z)
                || !request.TryGetFloat("radius", out float radius))
            {
                return BridgeResponse.Error(400, "provide ?x=&z=&radius= (metres); optional &height=<target metres>&strength=&frames=");
            }
            if (!IsFinite(x) || !IsFinite(z) || !IsFinite(radius))
            {
                return BridgeResponse.Error(400, "x, z and radius must be finite numbers");
            }
            if (x < -7000f || x > 7000f || z < -7000f || z > 7000f)
            {
                return BridgeResponse.Error(400, "x/z must be inside the playable map (-7000..7000)");
            }
            radius = math.clamp(radius, 2f, 400f);
            request.TryGetFloat("strength", out float strength);
            if (!(strength > 0f)) strength = 8f;
            strength = math.clamp(strength, 0.5f, 20f);
            int frames = 24;
            if (request.TryGetInt("frames", out int rawFrames)) frames = Math.Max(1, Math.Min(rawFrames, 120));

            if (!TryFindTerrainPrefab(TerraformingType.Level, TerraformingTarget.Height, out Entity prefabEntity))
            {
                return BridgeResponse.Error(503, "no unlocked Level/Height terraforming prefab was found in the loaded prefabs");
            }
            TerrainSystem terrain = World.GetOrCreateSystemManaged<TerrainSystem>();
            TerrainHeightData data = terrain.GetHeightData(true);
            float startY = TerrainUtils.SampleHeight(ref data, new float3(x, 0f, z));
            float targetY = request.TryGetFloat("height", out float rawHeight) ? rawHeight : startY;
            if (!IsFinite(targetY)) return BridgeResponse.Error(400, "height must be a finite number");
            if (targetY < -500f || targetY > 3000f)
            {
                return BridgeResponse.Error(400, "height is outside the plausible terrain range (-500..3000 m)");
            }

            Texture texture = null;
            try
            {
                TerrainToolSystem tool = World.GetOrCreateSystemManaged<TerrainToolSystem>();
                BrushPrefab brushPrefab = tool.brushType;
                if (brushPrefab != null) texture = brushPrefab.m_Texture;
            }
            catch { }

            m_TerrainRequest = request;
            m_TerrainX = x;
            m_TerrainZ = z;
            m_TerrainRadius = radius;
            m_TerrainTargetHeight = targetY;
            m_TerrainStrength = strength;
            m_TerrainFramesTotal = frames;
            m_TerrainFrame = 0;
            m_TerrainPrefabEntity = prefabEntity;
            m_TerrainTexture = texture;
            m_TerrainStartHeight = startY;
            // null => complete asynchronously once TickTerrainJob finishes.
            return null;
        }

        /// <summary>Called every UIUpdate by BridgeSystem while a flatten job is active.</summary>
        internal void TickTerrainJob()
        {
            if (m_TerrainRequest == null) return;
            BridgeRequest request = m_TerrainRequest;
            try
            {
                TerrainSystem terrain = World.GetOrCreateSystemManaged<TerrainSystem>();
                float t = m_TerrainFramesTotal <= 1 ? 1f : (float)m_TerrainFrame / (m_TerrainFramesTotal - 1);
                // Level brush uses brush.m_Position.xz as the center, m_Target.y as target height and m_Size as diameter.
                var brush = new Brush
                {
                    m_Tool = m_TerrainPrefabEntity,
                    m_Position = new float3(m_TerrainX, m_TerrainStartHeight, m_TerrainZ),
                    m_Target = new float3(m_TerrainX, m_TerrainTargetHeight, m_TerrainZ),
                    m_Start = new float3(m_TerrainX, m_TerrainStartHeight, m_TerrainZ),
                    m_Angle = 0f,
                    m_Size = m_TerrainRadius * 2f,
                    m_Strength = m_TerrainStrength,
                    m_Opacity = 1f,
                };
                if (m_TerrainFrame >= m_TerrainFramesTotal)
                {
                    TerrainHeightData readback = terrain.GetHeightData(true);
                    float endY = TerrainUtils.SampleHeight(ref readback, new float3(m_TerrainX, 0f, m_TerrainZ));
                    float nx = m_TerrainX + m_TerrainRadius * 0.5f;
                    float nz = m_TerrainZ + m_TerrainRadius * 0.5f;
                    float sideY = TerrainUtils.SampleHeight(ref readback, new float3(nx, 0f, nz));
                    var payload = new
                    {
                        flattened = true,
                        x = m_TerrainX,
                        z = m_TerrainZ,
                        radius = m_TerrainRadius,
                        targetHeight = m_TerrainTargetHeight,
                        startHeight = m_TerrainStartHeight,
                        endHeight = endY,
                        probeHeightHalfRadiusAway = sideY,
                        frames = m_TerrainFramesTotal,
                        strength = m_TerrainStrength,
                        note = "Level brush applied via TerrainSystem.ApplyBrush through the native GPU terrain kernel. Readback can lag one frame; verify with /city/terrain. No undo entry and no object cleanup: flatten before placing buildings/roads.",
                    };
                    m_TerrainRequest = null;
                    request.Complete(BridgeResponse.Json(payload));
                    return;
                }
                Bounds2 bounds = ToolUtils.GetBounds(brush);
                terrain.ApplyBrush(TerraformingType.Level, bounds, brush, m_TerrainTexture);
                m_TerrainFrame++;
            }
            catch (Exception e)
            {
                m_TerrainRequest = null;
                try
                {
                    request.Complete(BridgeResponse.Error(500, "terrain flatten failed: " + e.GetType().Name + ": " + e.Message));
                }
                catch { }
            }
        }

        private static bool IsFinite(float value)
        {
            return !float.IsNaN(value) && !float.IsInfinity(value);
        }
    }
}
