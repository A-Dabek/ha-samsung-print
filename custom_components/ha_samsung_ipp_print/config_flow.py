"""Set up a single app queue using its internal Supervisor hostname."""

import voluptuous as vol

from homeassistant import config_entries

from .const import CONF_HOST, DOMAIN, normalize_host
from .transport import verify_queue


class SamsungIppPrintConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Register one verified Samsung CUPS queue, with no network discovery."""

    VERSION = 1

    async def async_step_user(self, user_input=None):
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        errors: dict[str, str] = {}
        default = "local-ha-samsung-print.local.hass.io"
        if user_input is not None:
            default = user_input[CONF_HOST]
            try:
                host = normalize_host(default)
            except ValueError:
                errors[CONF_HOST] = "invalid_host"
            else:
                # Claim the singleton before I/O, so two open flows cannot
                # independently finish by connecting to two different queues.
                await self.async_set_unique_id(DOMAIN)
                self._abort_if_unique_id_configured()
                try:
                    await verify_queue(self.hass, host)
                except (ValueError, OSError):
                    errors["base"] = "cannot_connect"
                else:
                    return self.async_create_entry(
                        title="Samsung Print", data={CONF_HOST: host}
                    )

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({vol.Required(CONF_HOST, default=default): str}),
            errors=errors,
        )
