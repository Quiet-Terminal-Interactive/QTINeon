## Relay-side session membership for [NeonRelay].
##
## Sessions map client IDs to peers (client ID 1 is the host); an address index finds the peer
## behind a source address. An address belongs to at most one peer and a client ID to at most
## one address. Peers are [Dictionary]s with [code]session_id[/code], [code]client_id[/code],
## [code]address[/code] and [code]last_seen[/code].

var _sessions: Dictionary = {}
var _by_address: Dictionary = {}
var _order: Array = []


## Returns the host peer of [param session_id], or [code]null[/code].
func host(session_id: int) -> Variant:
	return member(session_id, 1)


## Returns the peer with [param client_id] in [param session_id], or [code]null[/code].
func member(session_id: int, client_id: int) -> Variant:
	var members: Dictionary = _sessions.get(session_id, {})
	return members.get(client_id)


## Returns the peer at [param address], or [code]null[/code].
func peer_at(address: String) -> Variant:
	return _by_address.get(address)


## Returns the members of [param session_id] ordered by client ID (host first).
func members(session_id: int) -> Array:
	var m: Dictionary = _sessions.get(session_id, {})
	var ids := m.keys()
	ids.sort()
	var out: Array = []
	for id in ids:
		out.append(m[id])
	return out


## Returns the number of clients (not counting the host) in [param session_id].
func client_count(session_id: int) -> int:
	if not _sessions.has(session_id):
		return 0
	var m: Dictionary = _sessions[session_id]
	return m.size() - (1 if m.has(1) else 0)


## Returns the number of clients across all sessions.
func total_clients() -> int:
	var total := 0
	for sid in _sessions:
		total += client_count(sid)
	return total


## Registers a new session with its host at [param address].
func register_host(session_id: int, address: String, now_ms: int) -> void:
	var h := {"session_id": session_id, "client_id": 1, "address": address, "last_seen": now_ms}
	_sessions[session_id] = {1: h}
	_order.append(session_id)
	_by_address[address] = h


## Binds [param client_id] to [param address], replacing any earlier binding of either.
func bind(session_id: int, client_id: int, address: String, now_ms: int) -> void:
	if not _sessions.has(session_id):
		return
	var at: Variant = _by_address.get(address)
	if at != null:
		remove(at)
	var prev: Variant = member(session_id, client_id)
	if prev != null:
		remove(prev)
	var p := {"session_id": session_id, "client_id": client_id, "address": address, "last_seen": now_ms}
	_sessions[session_id][client_id] = p
	_by_address[address] = p


## Removes one peer.
func remove(peer: Dictionary) -> void:
	var m: Dictionary = _sessions.get(peer["session_id"], {})
	if m.has(peer["client_id"]) and is_same(m[peer["client_id"]], peer):
		m.erase(peer["client_id"])
	if _by_address.has(peer["address"]) and is_same(_by_address[peer["address"]], peer):
		_by_address.erase(peer["address"])


## Removes a session and returns its former members.
func remove_session(session_id: int) -> Array:
	var former := members(session_id)
	_sessions.erase(session_id)
	_order.erase(session_id)
	for p in former:
		if _by_address.has(p["address"]) and is_same(_by_address[p["address"]], p):
			_by_address.erase(p["address"])
	return former


## Marks the peer at [param address] as heard from.
func touch(address: String, now_ms: int) -> void:
	var p: Variant = _by_address.get(address)
	if p != null:
		p["last_seen"] = now_ms


## Returns peers silent for longer than [param threshold_ms]: hosts first, then clients.
func stale_peers(now_ms: int, threshold_ms: int) -> Array:
	var hosts: Array = []
	var clients: Array = []
	for sid in _order.duplicate():
		for p in members(sid):
			if now_ms - int(p["last_seen"]) > threshold_ms:
				if p["client_id"] == 1:
					hosts.append(p)
				else:
					clients.append(p)
	return hosts + clients
