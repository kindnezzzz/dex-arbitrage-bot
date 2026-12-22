"""Route discovery (Phases 5-6). Discovers valid token paths across DEX
combinations, rejects unsupported or duplicate routes, ranks by expected net
profit, and recomputes when pool state changes."""
