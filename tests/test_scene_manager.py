import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.exceptions import HomeAssistantError

from custom_components.res_scene.const import (
    UNAVAILABLE_ENTITY_POLICY_EXCLUDE,
    UNAVAILABLE_ENTITY_POLICY_KEEP_PREVIOUS,
)
from custom_components.res_scene.scene_manager import ResSceneManager


def make_state(entity_id, state, **attributes):
    return SimpleNamespace(entity_id=entity_id, state=state, attributes=attributes)


class FakeStates:
    def __init__(self, states=None):
        self._states = states or {}

    def get(self, entity_id):
        return self._states.get(entity_id)


class FakeStore:
    def __init__(self):
        self.async_save = AsyncMock()


class ResSceneManagerTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.store = FakeStore()
        self.hass = SimpleNamespace(
            states=FakeStates(),
            services=SimpleNamespace(async_call=AsyncMock()),
        )

    async def test_exclude_omits_unavailable_and_unknown_entities(self):
        stored_data = {
            "test": {
                "switch.unavailable": {"state": STATE_ON, "attributes": {}},
                "switch.unknown": {"state": STATE_OFF, "attributes": {}},
            }
        }
        self.hass.states = FakeStates(
            {
                "switch.unavailable": make_state(
                    "switch.unavailable", STATE_UNAVAILABLE
                ),
                "switch.unknown": make_state("switch.unknown", STATE_UNKNOWN),
                "switch.available": make_state("switch.available", STATE_ON),
            }
        )
        manager = ResSceneManager(self.hass, self.store, stored_data)

        with patch(
            "custom_components.res_scene.scene_manager.async_dispatcher_send"
        ):
            await manager.save_scene(
                "test",
                ["switch.unavailable", "switch.unknown", "switch.available"],
                unavailable_entity_policy=UNAVAILABLE_ENTITY_POLICY_EXCLUDE,
            )

        self.assertEqual(
            stored_data["test"],
            {"switch.available": {"state": STATE_ON, "attributes": {}}},
        )

    async def test_keep_previous_retains_valid_state_for_unavailable_entities(self):
        previous = {"state": STATE_ON, "attributes": {"friendly_name": "Saved"}}
        stored_data = {"test": {"switch.target": previous}}
        self.hass.states = FakeStates(
            {"switch.target": make_state("switch.target", STATE_UNKNOWN)}
        )
        manager = ResSceneManager(self.hass, self.store, stored_data)

        with patch(
            "custom_components.res_scene.scene_manager.async_dispatcher_send"
        ):
            await manager.save_scene(
                "test",
                ["switch.target"],
                unavailable_entity_policy=UNAVAILABLE_ENTITY_POLICY_KEEP_PREVIOUS,
            )

        self.assertEqual(stored_data["test"], {"switch.target": previous})

    async def test_deleted_entity_never_uses_previous_state(self):
        stored_data = {
            "test": {
                "switch.deleted": {"state": STATE_ON, "attributes": {}},
                "switch.available": {"state": STATE_OFF, "attributes": {}},
            }
        }
        self.hass.states = FakeStates(
            {"switch.available": make_state("switch.available", STATE_ON)}
        )
        manager = ResSceneManager(self.hass, self.store, stored_data)

        with patch(
            "custom_components.res_scene.scene_manager.async_dispatcher_send"
        ):
            await manager.save_scene(
                "test",
                ["switch.deleted", "switch.available"],
                unavailable_entity_policy=UNAVAILABLE_ENTITY_POLICY_KEEP_PREVIOUS,
            )

        self.assertEqual(
            stored_data["test"],
            {"switch.available": {"state": STATE_ON, "attributes": {}}},
        )

    async def test_empty_snapshot_does_not_overwrite_existing_scene(self):
        previous = {"switch.deleted": {"state": STATE_ON, "attributes": {}}}
        stored_data = {"test": previous.copy()}
        manager = ResSceneManager(self.hass, self.store, stored_data)

        with self.assertRaises(HomeAssistantError):
            await manager.save_scene(
                "test",
                ["switch.deleted"],
                unavailable_entity_policy=UNAVAILABLE_ENTITY_POLICY_KEEP_PREVIOUS,
            )

        self.assertEqual(stored_data["test"], previous)
        self.store.async_save.assert_not_awaited()

    async def test_apply_skips_unusable_saved_and_current_states(self):
        stored_data = {
            "test": {
                "switch.bad_saved": {
                    "state": STATE_UNAVAILABLE,
                    "attributes": {},
                },
                "switch.deleted": {"state": STATE_ON, "attributes": {}},
                "switch.unavailable": {"state": STATE_ON, "attributes": {}},
            }
        }
        self.hass.states = FakeStates(
            {
                "switch.bad_saved": make_state("switch.bad_saved", STATE_ON),
                "switch.unavailable": make_state(
                    "switch.unavailable", STATE_UNAVAILABLE
                ),
            }
        )
        manager = ResSceneManager(self.hass, self.store, stored_data)

        self.assertTrue(await manager.apply_scene("test"))
        self.hass.services.async_call.assert_not_awaited()

    async def test_apply_isolates_entity_failure(self):
        stored_data = {
            "test": {
                "switch.one": {"state": STATE_ON, "attributes": {}},
                "switch.two": {"state": STATE_OFF, "attributes": {}},
            }
        }
        manager = ResSceneManager(self.hass, self.store, stored_data)
        manager.apply_state = AsyncMock(
            side_effect=[RuntimeError("failed"), True]
        )

        self.assertFalse(await manager.apply_scene("test"))
        self.assertEqual(manager.apply_state.await_count, 2)

    async def test_state_listener_is_removed_when_service_call_fails(self):
        manager = ResSceneManager(self.hass, self.store, {})
        self.hass.services.async_call.side_effect = RuntimeError("failed")
        remove_listener = Mock()

        with patch(
            "custom_components.res_scene.scene_manager.async_track_state_change_event",
            return_value=remove_listener,
        ):
            with self.assertRaises(RuntimeError):
                await manager.async_call_and_wait_state(
                    "light.target", "light", "turn_on"
                )

        remove_listener.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
