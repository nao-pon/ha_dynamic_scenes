from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry
from homeassistant.helpers.storage import Store

from .const import (
    ACTION_TIMEOUT_DEFAULT,
    ATTR_UNAVAILABLE_ENTITY_POLICY,
    DOMAIN,
    STORE_VERSION,
    UNAVAILABLE_ENTITY_POLICIES,
    UNAVAILABLE_ENTITY_POLICY_DEFAULT,
)
from .scene_manager import ResSceneManager

PLATFORMS = ["scene", "select"]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry):
    """
    Initialize the integration: set up persistent storage and the scene manager, restore saved scenes, forward platform setups, and register scene services.

    Parameters:
        hass (HomeAssistant): Home Assistant core instance.
        entry (ConfigEntry): Configuration entry for this integration.

    Returns:
        True when setup completes successfully.
    """
    store = Store(hass, STORE_VERSION, f"{DOMAIN}.json")
    stored_data = await store.async_load() or {}

    # make DOMAIN key
    hass.data.setdefault(DOMAIN, {"entities": {}})

    # initialize manager
    if "manager" not in hass.data[DOMAIN]:
        hass.data[DOMAIN]["manager"] = ResSceneManager(hass, store, stored_data)

    manager: ResSceneManager = hass.data[DOMAIN]["manager"]

    manager.set_user_options(
        {
            "restore_light_attributes": entry.options.get(
                "restore_light_attributes", False
            ),
            "action_timeout": entry.options.get(
                "action_timeout", ACTION_TIMEOUT_DEFAULT
            ),
        }
    )

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # Restore saved scene
    await manager.restore_scenes()

    # regist service
    async def save_scene(call):
        """
        Create or update a saved scene from service call data and persist it via the scene manager.

        Parameters:
            call (homeassistant.core.ServiceCall): Service call carrying scene data in call.data. Recognized keys:
                - scene_id: (str) Identifier for the scene (required).
                - snapshot_entities: (iterable[str]) Entity IDs to include.
                - snapshot_areas: (iterable[str]) Area IDs whose entities will be included.
                - snapshot_labels: (iterable[str]) Label IDs whose entities will be included.
                - unavailable_entity_policy: How to handle unavailable or unknown entities.
                - Any user option keys to override manager defaults.

        Raises:
            HomeAssistantError: If "scene_id" is missing or if no valid entities are found to include in the scene.
        """
        scene_id = call.data.get("scene_id", "")

        # If no scene_id, raise an error
        if not scene_id:
            raise HomeAssistantError(
                "Missing required field: scene_id.",
                translation_key="no_scene_id",
                translation_domain=DOMAIN,
            )

        # Collect snapshot entities (initial list)
        snapshot_entities = set(call.data.get("snapshot_entities") or [])

        # Get entity registry
        ent_reg = entity_registry.async_get(hass)

        # Expand entities from areas
        snapshot_areas = call.data.get("snapshot_areas") or []
        for area_id in snapshot_areas:
            area_entries = entity_registry.async_entries_for_area(ent_reg, area_id)
            snapshot_entities.update(
                area_entry.entity_id for area_entry in area_entries
            )

        # Expand entities from labels
        snapshot_labels = call.data.get("snapshot_labels") or []
        all_entities = ent_reg.entities.values()
        for label_id in snapshot_labels:
            label_entities = [
                label_entry.entity_id
                for label_entry in all_entities
                if label_id in getattr(label_entry, "labels", set())
            ]
            snapshot_entities.update(label_entities)
        # Filter out non-existing entities
        states = hass.states
        snapshot_entities = {
            entity_id
            for entity_id in snapshot_entities
            if states.get(entity_id) is not None
        }

        # If no valid entities remain, raise an error
        if not snapshot_entities:
            raise HomeAssistantError(
                "No valid entities found.",
                translation_key="no_valid_entities",
                translation_domain=DOMAIN,
            )

        # Build options dictionary using user options defaults
        options = {
            key: call.data.get(key, default)
            for key, default in manager.get_user_options().items()
        }

        unavailable_entity_policy = call.data.get(
            ATTR_UNAVAILABLE_ENTITY_POLICY, UNAVAILABLE_ENTITY_POLICY_DEFAULT
        )
        if unavailable_entity_policy not in UNAVAILABLE_ENTITY_POLICIES:
            raise HomeAssistantError(
                f"Invalid {ATTR_UNAVAILABLE_ENTITY_POLICY}: "
                f"{unavailable_entity_policy!r}. Expected one of: "
                f"{', '.join(sorted(UNAVAILABLE_ENTITY_POLICIES))}."
            )

        # Save scene
        await manager.save_scene(
            scene_id,
            list(snapshot_entities),
            options,
            unavailable_entity_policy=unavailable_entity_policy,
        )

    async def delete_scene(call):
        """
        Delete the scene associated with the provided scene entity, if one exists.

        Parameters:
            call (ServiceCall): Service call data containing the "entity_id" of the scene entity to delete. If "entity_id" is missing or the entity is not associated with a stored scene, the function does nothing.
        """
        entity_id = call.data.get("entity_id")
        if entity_id:
            if entity := hass.data[DOMAIN]["entities"].get(entity_id):
                scene_id = entity._scene_id
                await manager.delete_scene(scene_id)

    async def apply_scene(call):
        """
        Apply the scene associated with the provided scene entity.

        Parameters:
            call (ServiceCall): Service call data containing the "entity_id" of the scene entity to apply.
        """
        entity_id = call.data.get("entity_id")
        if entity_id:
            if entity := hass.data[DOMAIN]["entities"].get(entity_id):
                scene_id = entity._scene_id
                await manager.apply_scene(scene_id)

    hass.services.async_register(DOMAIN, "create", save_scene)
    hass.services.async_register(DOMAIN, "delete", delete_scene)
    # hass.services.async_register(DOMAIN, "apply", apply_scene)

    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry):
    """
    Unload the integration's platforms and remove its manager instance from hass.data.

    Returns:
        True if platforms were unloaded successfully, False otherwise.
    """
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)

    if unload_ok:
        domain_data = hass.data.get(DOMAIN)
        if domain_data is not None:
            domain_data.pop("manager", None)
    return unload_ok
