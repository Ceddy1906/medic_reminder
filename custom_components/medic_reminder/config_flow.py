"""Config flow for Medic Reminder."""
from __future__ import annotations

import uuid
from copy import deepcopy
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, OptionsFlow
from homeassistant.core import callback
from homeassistant.data_entry_flow import section
from homeassistant.helpers.selector import (
    BooleanSelector,
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TimeSelector,
)

from .const import (
    ACTION_BRING,
    ACTION_CALENDAR,
    ACTION_NOTIFY,
    CONF_ACTION_TIME,
    CONF_MED_ACTION_DAYS,
    CONF_MED_ACTION_TYPE,
    CONF_MED_BRING_LIST,
    CONF_MED_CALENDAR,
    CONF_MED_DOSAGE,
    CONF_MED_EVENING,
    CONF_MED_FREQUENCY,
    CONF_MED_ID,
    CONF_MED_MORNING,
    CONF_MED_NAME,
    CONF_MED_NIGHT,
    CONF_MED_NOON,
    CONF_MED_NOTIFY,
    CONF_MED_PACKAGE_SIZE,
    CONF_MED_PRE_NOTIFY_DAYS,
    CONF_MED_PRE_NOTIFY_ENABLED,
    CONF_MED_PRE_NOTIFY_SERVICE,
    CONF_MEDICATIONS,
    DEFAULT_ACTION_DAYS,
    DEFAULT_ACTION_TIME,
    DEFAULT_PRE_NOTIFY_DAYS,
    DOMAIN,
    FREQ_DAILY,
    FREQ_DIVISOR,
    STATE_CURRENT_COUNT,
)

_MENU_ADD      = "add_medication"
_MENU_EDIT     = "edit_medication"
_MENU_DELETE   = "delete_medication"
_MENU_STOCK    = "adjust_stock"
_MENU_SETTINGS = "global_settings"

_SECTION_INTAKE  = "intake"
_SECTION_PACKAGE = "package"

# Texts that are built at runtime (menu table, list labels) and therefore
# cannot come from the translation files. Everything else lives there.
_TEXTS: dict[str, dict[str, Any]] = {
    "de": {
        "unit": "Stk",
        "days_unit": "Tage",
        "empty": "Noch keine Medikamente eingerichtet.",
        "header": ("Medikament", "Schema", "Bestand", "Reicht noch"),
        "package": "Packung",
        "stock": "Bestand",
        "frequency": {
            "daily": "täglich",
            "every_2d": "alle 2 Tage",
            "every_3d": "alle 3 Tage",
            "2x_week": "2×/Woche",
            "3x_week": "3×/Woche",
            "1x_week": "1×/Woche",
        },
        "action": {
            ACTION_BRING: "Bring!",
            ACTION_CALENDAR: "Kalender",
            ACTION_NOTIFY: "Benachrichtigung",
        },
        "current_action": "Aktuell eingestellt: **{action}**",
    },
    "en": {
        "unit": "pcs",
        "days_unit": "days",
        "empty": "No medications configured yet.",
        "header": ("Medication", "Schedule", "Stock", "Lasts"),
        "package": "Package",
        "stock": "Stock",
        "frequency": {
            "daily": "daily",
            "every_2d": "every 2 days",
            "every_3d": "every 3 days",
            "2x_week": "2×/week",
            "3x_week": "3×/week",
            "1x_week": "1×/week",
        },
        "action": {
            ACTION_BRING: "Bring!",
            ACTION_CALENDAR: "Calendar",
            ACTION_NOTIFY: "Notification",
        },
        "current_action": "Currently set: **{action}**",
    },
}


def _texts(hass) -> dict[str, Any]:
    return _TEXTS["de" if hass.config.language.startswith("de") else "en"]


def _number(min_val: float, max_val: float, step: float, unit: str | None = None) -> NumberSelector:
    config = NumberSelectorConfig(min=min_val, max=max_val, step=step, mode=NumberSelectorMode.BOX)
    if unit:
        config["unit_of_measurement"] = unit
    return NumberSelector(config)


def _notify_selector(hass, medications: list[dict] | None = None) -> SelectSelector | TextSelector:
    """Return a selector for notify services.

    Combines HA-registered notify services with any manually entered service
    names already saved across all medications in this integration instance.
    Always allows custom_value so new names can be typed in freely.
    """
    registered = set(hass.services.async_services().get("notify", {}).keys())

    saved: set[str] = set()
    for med in (medications or []):
        for key in (CONF_MED_NOTIFY, CONF_MED_PRE_NOTIFY_SERVICE):
            val = med.get(key)
            if val:
                saved.add(val)

    all_services = sorted(registered | saved)

    if all_services:
        return SelectSelector(SelectSelectorConfig(
            options=all_services,
            mode=SelectSelectorMode.DROPDOWN,
            custom_value=True,
        ))
    # No services at all → plain text input
    return TextSelector()


def _fmt(value: Any) -> str:
    """Format a number without a trailing .0 (1.0 → 1, 0.5 → 0.5)."""
    try:
        return f"{round(float(value), 1):g}"
    except (TypeError, ValueError):
        return str(value)


def _schedule(med: dict) -> str:
    return "-".join(
        _fmt(med.get(key, 0))
        for key in (CONF_MED_MORNING, CONF_MED_NOON, CONF_MED_EVENING, CONF_MED_NIGHT)
    )


def _med_title(med: dict) -> str:
    return f"{med[CONF_MED_NAME]} {med.get(CONF_MED_DOSAGE, '')}".strip()


def _cell(value: str) -> str:
    """Make a value safe for a markdown table cell."""
    return value.replace("|", "\\|").replace("\n", " ")


class MedicReminderConfigFlow(ConfigFlow, domain=DOMAIN):
    """Initial setup flow."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None):
        if user_input is not None:
            return self.async_create_entry(
                title="Medic Reminder",
                data={},
                options={
                    CONF_ACTION_TIME: user_input[CONF_ACTION_TIME],
                    CONF_MEDICATIONS: [],
                },
            )
        schema = vol.Schema({
            vol.Required(CONF_ACTION_TIME, default=DEFAULT_ACTION_TIME): TimeSelector(),
        })
        return self.async_show_form(step_id="user", data_schema=schema)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return MedicReminderOptionsFlow(config_entry)


class MedicReminderOptionsFlow(OptionsFlow):
    """Options flow for managing medications."""

    def __init__(self, config_entry: ConfigEntry) -> None:
        self._entry = config_entry
        self._medications: list[dict] = deepcopy(config_entry.options.get(CONF_MEDICATIONS, []))
        self._action_time: str = config_entry.options.get(CONF_ACTION_TIME, DEFAULT_ACTION_TIME)
        self._new_med: dict = {}
        self._stock_med_id: str | None = None
        self._delete_med_id: str | None = None

    def _coordinator(self):
        return self.hass.data.get(DOMAIN, {}).get(self._entry.entry_id)

    def _current_count(self, med: dict) -> float:
        current = med.get(CONF_MED_PACKAGE_SIZE, 0)
        coordinator = self._coordinator()
        if coordinator and coordinator.data:
            data = coordinator.data.get(med[CONF_MED_ID], {})
            current = data.get(STATE_CURRENT_COUNT, current)
        return float(current)

    def _days_left(self, med: dict) -> str:
        per_intake = sum(
            float(med.get(key, 0))
            for key in (CONF_MED_MORNING, CONF_MED_NOON, CONF_MED_EVENING, CONF_MED_NIGHT)
        )
        if per_intake <= 0:
            return "–"
        dose = per_intake / FREQ_DIVISOR.get(med.get(CONF_MED_FREQUENCY, FREQ_DAILY), 1.0)
        return f"{int(self._current_count(med) / dose)} {_texts(self.hass)['days_unit']}"

    def _overview(self) -> str:
        texts = _texts(self.hass)
        if not self._medications:
            return texts["empty"]
        lines = [
            "| " + " | ".join(texts["header"]) + " |",
            "|:--|:--|--:|--:|",
        ]
        for med in self._medications:
            schedule = _schedule(med)
            frequency = med.get(CONF_MED_FREQUENCY, FREQ_DAILY)
            if frequency != FREQ_DAILY:
                schedule += f" ({texts['frequency'].get(frequency, frequency)})"
            lines.append(
                f"| **{_cell(_med_title(med))}** | {schedule} "
                f"| {_fmt(self._current_count(med))} {texts['unit']} | {self._days_left(med)} |"
            )
        return "\n".join(lines)

    def _med_select_schema(self, with_stock: bool = False) -> vol.Schema:
        texts = _texts(self.hass)
        options = []
        for med in self._medications:
            if with_stock:
                detail = f"{texts['stock']}: {_fmt(self._current_count(med))} {texts['unit']}"
            else:
                detail = f"{_schedule(med)}, {texts['package']}: {_fmt(med.get(CONF_MED_PACKAGE_SIZE, '?'))} {texts['unit']}"
            options.append({"value": med[CONF_MED_ID], "label": f"{_med_title(med)}  ({detail})"})
        return vol.Schema({
            vol.Required("medication"): SelectSelector(
                SelectSelectorConfig(options=options, mode=SelectSelectorMode.LIST)
            ),
        })

    def _options(self) -> dict[str, Any]:
        return {
            CONF_ACTION_TIME: self._action_time,
            CONF_MEDICATIONS: deepcopy(self._medications),
        }

    async def _persist(self) -> None:
        """Save right away: the dialog can be closed with X at any time.

        The reload creates/removes entities and reschedules the daily job.
        """
        if self.hass.config_entries.async_update_entry(self._entry, options=self._options()):
            await self.hass.config_entries.async_reload(self._entry.entry_id)

    def _find(self, med_id: str | None) -> dict | None:
        return next((m for m in self._medications if m[CONF_MED_ID] == med_id), None)

    # ── Main menu ─────────────────────────────────────────────────────────────

    async def async_step_init(self, user_input: dict[str, Any] | None = None):
        return await self.async_step_menu()

    async def async_step_menu(self, user_input: dict[str, Any] | None = None):
        options = [_MENU_ADD]
        if self._medications:
            options += [_MENU_EDIT, _MENU_STOCK, _MENU_DELETE]
        # No "save" entry: every change is persisted as soon as it is confirmed.
        options.append(_MENU_SETTINGS)

        return self.async_show_menu(
            step_id="menu",
            menu_options=options,
            description_placeholders={"medications": self._overview()},
        )

    # ── Global settings ───────────────────────────────────────────────────────

    async def async_step_global_settings(self, user_input: dict[str, Any] | None = None):
        if user_input is not None:
            self._action_time = user_input[CONF_ACTION_TIME]
            await self._persist()
            return await self.async_step_menu()
        schema = vol.Schema({
            vol.Required(CONF_ACTION_TIME, default=self._action_time): TimeSelector(),
        })
        return self.async_show_form(step_id="global_settings", data_schema=schema)

    # ── Add medication ────────────────────────────────────────────────────────

    async def async_step_add_medication(self, user_input: dict[str, Any] | None = None):
        self._new_med = {}
        return await self.async_step_med_basic()

    # ── Edit medication ───────────────────────────────────────────────────────

    async def async_step_edit_medication(self, user_input: dict[str, Any] | None = None):
        if user_input is not None:
            self._new_med = deepcopy(self._find(user_input["medication"]) or {})
            return await self.async_step_med_basic()

        return self.async_show_form(
            step_id="edit_medication", data_schema=self._med_select_schema()
        )

    # ── Delete medication ─────────────────────────────────────────────────────

    async def async_step_delete_medication(self, user_input: dict[str, Any] | None = None):
        if user_input is not None:
            self._delete_med_id = user_input["medication"]
            return await self.async_step_delete_confirm()

        return self.async_show_form(
            step_id="delete_medication", data_schema=self._med_select_schema()
        )

    async def async_step_delete_confirm(self, user_input: dict[str, Any] | None = None):
        med = self._find(self._delete_med_id)
        if med is None:
            return await self.async_step_menu()
        return self.async_show_menu(
            step_id="delete_confirm",
            menu_options=["delete_cancel", "delete_execute"],
            description_placeholders={"med_name": _med_title(med)},
        )

    async def async_step_delete_cancel(self, user_input: dict[str, Any] | None = None):
        self._delete_med_id = None
        return await self.async_step_menu()

    async def async_step_delete_execute(self, user_input: dict[str, Any] | None = None):
        self._medications = [m for m in self._medications if m[CONF_MED_ID] != self._delete_med_id]
        self._delete_med_id = None
        await self._persist()
        return await self.async_step_menu()

    # ── Adjust stock ──────────────────────────────────────────────────────────

    async def async_step_adjust_stock(self, user_input: dict[str, Any] | None = None):
        """Step 1: select which medication to adjust."""
        if user_input is not None:
            self._stock_med_id = user_input["medication"]
            return await self.async_step_adjust_stock_set()

        return self.async_show_form(
            step_id="adjust_stock", data_schema=self._med_select_schema(with_stock=True)
        )

    async def async_step_adjust_stock_set(self, user_input: dict[str, Any] | None = None):
        """Step 2: enter new current count."""
        med = self._find(self._stock_med_id)
        if med is None:
            return await self.async_step_menu()

        if user_input is not None:
            coordinator = self._coordinator()
            if coordinator:
                await coordinator.async_set_current_count(
                    self._stock_med_id, float(user_input["current_count"])
                )
            self._stock_med_id = None
            return await self.async_step_menu()

        # No package-size cap: the refill button adds whole packages on top
        # of the remaining stock.
        schema = vol.Schema({
            vol.Required("current_count", default=round(self._current_count(med), 1)): _number(
                0, 100000, 0.5, _texts(self.hass)["unit"]
            ),
        })
        return self.async_show_form(
            step_id="adjust_stock_set",
            data_schema=schema,
            description_placeholders={
                "med_name": med[CONF_MED_NAME],
                "dosage": med.get(CONF_MED_DOSAGE, ""),
                "package_size": _fmt(med.get(CONF_MED_PACKAGE_SIZE, "?")),
            },
        )

    # ── Step 1: Basic info ────────────────────────────────────────────────────

    async def async_step_med_basic(self, user_input: dict[str, Any] | None = None):
        if user_input is not None:
            # Sections arrive nested; medications are stored flat.
            data = dict(user_input)
            intake = data.pop(_SECTION_INTAKE)
            package = data.pop(_SECTION_PACKAGE)
            self._new_med.update({**data, **intake, **package})
            await self._persist_if_editing()
            return await self.async_step_med_action()

        defaults = self._new_med
        unit = _texts(self.hass)["unit"]

        def dose_field(key: str) -> tuple[vol.Required, NumberSelector]:
            return vol.Required(key, default=defaults.get(key, 0)), _number(0, 10, 0.5, unit)

        intake_schema = vol.Schema({
            **dict(dose_field(key) for key in (
                CONF_MED_MORNING, CONF_MED_NOON, CONF_MED_EVENING, CONF_MED_NIGHT
            )),
            vol.Required(CONF_MED_FREQUENCY, default=defaults.get(CONF_MED_FREQUENCY, FREQ_DAILY)):
                SelectSelector(SelectSelectorConfig(
                    options=list(FREQ_DIVISOR),
                    translation_key=CONF_MED_FREQUENCY,
                    mode=SelectSelectorMode.DROPDOWN,
                )),
        })
        package_schema = vol.Schema({
            vol.Required(CONF_MED_PACKAGE_SIZE, default=defaults.get(CONF_MED_PACKAGE_SIZE, 30)):
                _number(1, 1000, 1, unit),
        })
        schema = vol.Schema({
            vol.Required(CONF_MED_NAME,   default=defaults.get(CONF_MED_NAME, "")): TextSelector(),
            vol.Required(CONF_MED_DOSAGE, default=defaults.get(CONF_MED_DOSAGE, "")): TextSelector(),
            vol.Required(_SECTION_INTAKE):  section(intake_schema, {"collapsed": False}),
            vol.Required(_SECTION_PACKAGE): section(package_schema, {"collapsed": False}),
        })
        return self.async_show_form(step_id="med_basic", data_schema=schema)

    # ── Step 2: Action ────────────────────────────────────────────────────────

    async def async_step_med_action(self, user_input: dict[str, Any] | None = None):
        texts = _texts(self.hass)
        current = texts["action"].get(self._new_med.get(CONF_MED_ACTION_TYPE))
        return self.async_show_menu(
            step_id="med_action",
            menu_options=["med_action_bring", "med_action_calendar", "med_action_notify"],
            description_placeholders={
                "current": texts["current_action"].format(action=current) if current else "",
            },
        )

    async def async_step_med_action_bring(self, user_input: dict[str, Any] | None = None):
        return await self._action_form(
            ACTION_BRING, CONF_MED_BRING_LIST,
            EntitySelector(EntitySelectorConfig(domain="todo")), user_input,
        )

    async def async_step_med_action_calendar(self, user_input: dict[str, Any] | None = None):
        return await self._action_form(
            ACTION_CALENDAR, CONF_MED_CALENDAR,
            EntitySelector(EntitySelectorConfig(domain="calendar")), user_input,
        )

    async def async_step_med_action_notify(self, user_input: dict[str, Any] | None = None):
        return await self._action_form(
            ACTION_NOTIFY, CONF_MED_NOTIFY,
            _notify_selector(self.hass, self._medications), user_input,
        )

    async def _action_form(
        self,
        action_type: str,
        target_key: str,
        target_selector: Any,
        user_input: dict[str, Any] | None,
    ):
        """Show only the target field that belongs to the chosen action."""
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input.get(target_key):
                self._new_med.update(user_input)
                self._new_med[CONF_MED_ACTION_TYPE] = action_type
                await self._persist_if_editing()
                return await self.async_step_med_prenotify()
            errors[target_key] = f"required_for_{action_type}"

        defaults = {**self._new_med, **(user_input or {})}
        schema = vol.Schema({
            vol.Required(target_key, default=defaults.get(target_key) or vol.UNDEFINED):
                target_selector,
            vol.Required(CONF_MED_ACTION_DAYS, default=defaults.get(CONF_MED_ACTION_DAYS, DEFAULT_ACTION_DAYS)):
                _number(1, 60, 1, _texts(self.hass)["days_unit"]),
        })
        return self.async_show_form(
            step_id=f"med_action_{action_type}", data_schema=schema, errors=errors
        )

    # ── Step 3: Pre-notify ────────────────────────────────────────────────────

    async def async_step_med_prenotify(self, user_input: dict[str, Any] | None = None):
        if user_input is not None:
            # A cleared optional field is missing from user_input.
            self._new_med.pop(CONF_MED_PRE_NOTIFY_SERVICE, None)
            self._new_med.update(user_input)
            self._save_medication()
            await self._persist()
            return await self.async_step_menu()

        defaults = self._new_med
        schema = vol.Schema({
            vol.Required(CONF_MED_PRE_NOTIFY_ENABLED, default=defaults.get(CONF_MED_PRE_NOTIFY_ENABLED, False)):
                BooleanSelector(),
            vol.Required(CONF_MED_PRE_NOTIFY_DAYS, default=defaults.get(CONF_MED_PRE_NOTIFY_DAYS, DEFAULT_PRE_NOTIFY_DAYS)):
                _number(1, 90, 1, _texts(self.hass)["days_unit"]),
            # suggested_value instead of default, so the field can be cleared
            vol.Optional(
                CONF_MED_PRE_NOTIFY_SERVICE,
                description={"suggested_value": defaults.get(CONF_MED_PRE_NOTIFY_SERVICE)},
            ):
                _notify_selector(self.hass, self._medications),
        })
        return self.async_show_form(step_id="med_prenotify", data_schema=schema)

    # ── Helpers ───────────────────────────────────────────────────────────────

    async def _persist_if_editing(self) -> None:
        """Save a confirmed step of an existing medication.

        New medications have no id yet and are only saved once complete.
        """
        med_id = self._new_med.get(CONF_MED_ID)
        for i, med in enumerate(self._medications):
            if med[CONF_MED_ID] == med_id:
                self._medications[i] = deepcopy(self._new_med)
                await self._persist()
                return

    def _save_medication(self) -> None:
        if CONF_MED_ID not in self._new_med:
            self._new_med[CONF_MED_ID] = str(uuid.uuid4())
        med_id = self._new_med[CONF_MED_ID]
        existing = next((i for i, m in enumerate(self._medications) if m[CONF_MED_ID] == med_id), None)
        if existing is not None:
            self._medications[existing] = self._new_med
        else:
            self._medications.append(self._new_med)
        self._new_med = {}
