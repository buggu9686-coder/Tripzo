"""
TripWise AI - Intelligent Personalized Travel Planner.

Package layout
--------------
auth        – User registration, login & password verification
db          – SQLite persistence: attractions, saved trips, metadata
config      – All pricing/weighting constants in one place
fetcher     – Live destination look-up via OpenStreetMap (no API key)
recommender – Cosine-similarity attraction ranking
budget      – Cost estimation, overrun alerts & automatic downgrades
itinerary   – Day-wise schedule builder & city distance utilities
maps        – PyDeck route map & Where-to-Where guide helpers
planner     – Glue layer: wires recommender → budget → itinerary together
"""
