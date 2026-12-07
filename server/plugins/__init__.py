"""Built-in plugins, one package each, and the host they register with.

A plugin is a package under ``server/plugins/<id>/`` whose ``register(host)``
declares settings and actions. The host (``host.py``) loads them and hands the
engine their tool-exposed actions; plugins never see each other. This package
depends on the engine's registry types, the world layer and the runtime; the
engine never imports it.
"""
