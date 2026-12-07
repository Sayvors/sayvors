"""X (Twitter) integration: OAuth 2.0 PKCE, inbound events, publishing.

The module mirrors ``channels/meta``: credentials live on the ``Channel`` row,
every provider call is isolated in one client, and everything is gated by
``X_CONNECT_ENABLED`` while the integration is being developed.
"""
