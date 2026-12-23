using System;
using System.Linq;
using Game;
using Game.Buildings;
using Game.Common;
using Game.Policies;
using Game.Prefabs;
using Unity.Entities;

namespace CS2MCP
{
    /// <summary>
    /// Per-building on/off via the vanilla "Out of Service" policy, the same
    /// path the building panel's power/operating toggle uses:
    /// ActionsSection.OnToggle -> PoliciesUISystem.ModifyPolicy -> a
    /// Game.Common.Event entity carrying Game.Policies.Modify, flushed by the
    /// end-of-frame barrier. The policy system updates the building's Policy
    /// buffer and refreshes Building.m_OptionMask (Inactive = bit 1 = 0x2).
    /// </summary>
    public sealed partial class RequestHandlers
    {
        private EntityArchetype m_ToggleEventArchetype;
        private bool m_ToggleEventArchetypeReady;
        private Entity m_OutOfServicePolicy = Entity.Null;

        private bool TryGetOutOfServicePolicy(out Entity policy, out BridgeResponse error)
        {
            policy = Entity.Null;
            error = null;
            if (m_OutOfServicePolicy != Entity.Null && EntityManager.Exists(m_OutOfServicePolicy))
            {
                policy = m_OutOfServicePolicy;
                return true;
            }
            UIInitializeSystem uiInitialize = World.GetExistingSystemManaged<UIInitializeSystem>();
            PrefabSystem prefabSystem = World.GetExistingSystemManaged<PrefabSystem>();
            if (uiInitialize == null || prefabSystem == null)
            {
                error = BridgeResponse.Error(503, "policy prefab systems are not available yet");
                return false;
            }
            PolicyPrefab outOfService = uiInitialize.policies?.FirstOrDefault(p => p != null && p.name == "Out of Service");
            if (outOfService == null)
            {
                error = BridgeResponse.Error(404, "vanilla policy prefab 'Out of Service' was not found");
                return false;
            }
            m_OutOfServicePolicy = prefabSystem.GetEntity(outOfService);
            if (m_OutOfServicePolicy == Entity.Null)
            {
                error = BridgeResponse.Error(404, "vanilla policy prefab 'Out of Service' has no entity");
                return false;
            }
            policy = m_OutOfServicePolicy;
            return true;
        }

        private BridgeResponse GetBuildingToggleState(BridgeRequest request)
        {
            if (!TryGetCity(out _, out BridgeResponse error))
            {
                return error;
            }
            if (!request.TryGetInt("index", out int index) || !request.TryGetInt("version", out int version))
            {
                return BridgeResponse.Error(400, "provide ?index=<int>&version=<int> (from /city/buildings)");
            }
            var entity = new Entity { Index = index, Version = version };
            if (!EntityManager.Exists(entity) || !EntityManager.HasComponent<Building>(entity))
            {
                return BridgeResponse.Error(404, "building entity was not found (stale id?)");
            }
            Building building = EntityManager.GetComponentData<Building>(entity);
            bool inactive = (building.m_OptionMask & (1u << (int)BuildingOption.Inactive)) != 0u;
            return BridgeResponse.Json(new
            {
                entity = new { index, version },
                inactive,
                enabled = !inactive,
                optionMask = building.m_OptionMask,
                note = "inactive is the vanilla Out of Service / Turned Off state (BuildingOption.Inactive); enabled = !inactive",
            });
        }

        private BridgeResponse ToggleBuilding(BridgeRequest request)
        {
            if (!TryGetCity(out _, out BridgeResponse error))
            {
                return error;
            }
            if (!request.TryGetInt("index", out int index) || !request.TryGetInt("version", out int version))
            {
                return BridgeResponse.Error(400, "provide ?index=<int>&version=<int> and ?enabled=true|false (or omit enabled to flip)");
            }
            var entity = new Entity { Index = index, Version = version };
            if (!EntityManager.Exists(entity))
            {
                return BridgeResponse.Error(404, "building entity was not found (stale id?)");
            }
            bool isBuilding = EntityManager.HasComponent<Building>(entity);
            bool isUpgrade = EntityManager.HasComponent<Game.Buildings.ServiceUpgrade>(entity);
            if (!isBuilding && !isUpgrade)
            {
                return BridgeResponse.Error(400, "entity is not a building or service upgrade (cannot toggle it like the panel power button)");
            }

            bool wasInactive;
            if (isBuilding)
            {
                Building b = EntityManager.GetComponentData<Building>(entity);
                wasInactive = (b.m_OptionMask & (1u << (int)BuildingOption.Inactive)) != 0u;
                // Toggling is the panel's operation only for targets carrying a Policy buffer,
                // city-service upkeep and a building efficiency buffer. Be explicit rather than
                // silently posting an event that nothing consumes.
                if (!EntityManager.HasComponent<Game.Policies.Policy>(entity) || !EntityManager.HasComponent<Game.Buildings.Efficiency>(entity))
                {
                    return BridgeResponse.Error(400, "this building has no operating-status toggle (vanilla only offers it for city service buildings/upgrades)");
                }
            }
            else
            {
                Extension ext = EntityManager.GetComponentData<Extension>(entity);
                wasInactive = (ext.m_Flags & ExtensionFlags.Disabled) != 0;
            }

            bool wantEnabled = !request.TryGetBool("enabled", out bool rawEnabled) ? wasInactive : rawEnabled;
            // Modify's "active" parameter means the policy is active; Out of Service active == building OFF.
            bool makeInactive = !wantEnabled;
            bool already = wasInactive == makeInactive;

            if (!already)
            {
                if (!TryGetOutOfServicePolicy(out Entity policyEntity, out error))
                {
                    return error;
                }
                if (!m_ToggleEventArchetypeReady)
                {
                    m_ToggleEventArchetype = EntityManager.CreateArchetype(
                        ComponentType.ReadWrite<Game.Common.Event>(),
                        ComponentType.ReadWrite<Game.Policies.Modify>());
                    m_ToggleEventArchetypeReady = true;
                }
                EndFrameBarrier barrier = World.GetExistingSystemManaged<EndFrameBarrier>();
                if (barrier == null)
                {
                    return BridgeResponse.Error(503, "EndFrameBarrier is not available");
                }
                var ecb = barrier.CreateCommandBuffer();
                Entity ev = ecb.CreateEntity(m_ToggleEventArchetype);
                ecb.SetComponent(ev, new Game.Policies.Modify(entity, policyEntity, makeInactive, 0f));
            }

            return BridgeResponse.Json(new
            {
                queued = !already,
                entity = new { index, version },
                wasInactive,
                requestEnabled = wantEnabled,
                expectedInactive = makeInactive,
                policy = "Out of Service",
                note = "queued a native Modify policy event through the EndFrameBarrier; it applies on the next simulation frames. Re-read /build/toggle/state to confirm.",
            });
        }
    }
}
