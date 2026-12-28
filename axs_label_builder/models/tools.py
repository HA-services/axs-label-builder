"""Helpers that behave the same way on every supported Odoo version."""
import base64


def get_param_int(env, key):
    params = env['ir.config_parameter'].sudo()
    if hasattr(params, 'get_param'):
        try:
            return int(params.get_param(key) or 0)
        except ValueError:
            return 0
    return params.get_int(key) or 0


def get_param_bool(env, key):
    params = env['ir.config_parameter'].sudo()
    if hasattr(params, 'get_param'):
        return params.get_param(key) not in (False, None, '', 'False', '0')
    return params.get_bool(key)


def set_param(env, key, value):
    params = env['ir.config_parameter'].sudo()
    if hasattr(params, 'set_param'):
        return params.set_param(key, value)
    if isinstance(value, bool):
        return params.set_bool(key, value)
    return params.set_int(key, value) if isinstance(value, int) else params.set_str(key, value)


def binary_bytes(value):
    """Raw bytes of a binary field value: base64 up to Odoo 19, a binary value object on Odoo 20."""
    if not value:
        return b''
    if hasattr(value, 'content'):
        return value.content
    return base64.b64decode(value)
