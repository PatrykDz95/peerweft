# Internet links, private DNS and application mesh

This is an experimental overlay for Peerweft traffic. All three features are optional. Start by pairing computers on a trusted LAN and comparing all four code groups. Use the same current build on every node in a routed path. The earlier 0.3 client supports direct mode only. Reinstall requirements when upgrading and rebuild or remove any stale native library.

## Direct internet link

Select the remote device and open **Dostęp i kopie → Internet, mesh i DNS → Adres internetowy i port danych**. Supply a reachable host and **data** port, for example `office.example.org:41322`. The remote app shows its mTLS port in the footer and under **Ustawienia → Sieć i prywatny DNS**. Clear the field to remove the override. The connection still must present the paired certificate. A local discovery result, configured endpoint and remembered address are tried in that order. Hostnames use the system resolver.

A reachable TCP service is required. Peerweft does not provision servers, open router ports, advertise a public directory or change firewall rules. The listener is IPv4. Use a controlled network path with restricted access for trials. Never expose the separate pairing listener to the internet. This prototype has no external security audit.

## Direct connection without a server (experiment)

Two paired computers can connect to each other through their routers by exchanging two short texts. This needs a few optional packages (about 1 MB). After installing `requirements.txt` run `python -m pip install --no-deps --only-binary=:all: -r requirements-ice-small.txt`. [Connecting a phone](web/PROTOCOL.md) uses the same packages.

1. On both computers select the other one and open **Dostęp i kopie → Połączenie bezpośrednie**.
2. On A click **Utwórz ofertę**, then save it as a file or copy it as text. Send it to B through a private channel.
3. On B click **Wczytaj ofertę** or **Wklej ofertę**. Send the resulting answer back to A.
4. On A click **Wczytaj odpowiedź** or **Wklej odpowiedź**. Both windows show the result. The exchange must finish within 10 minutes and both apps must stay open.
5. Delete the exchanged files on both computers.

Between two home routers **both** computers usually need a STUN server, which tells a computer its public address. Setting it on one side only is not enough. Peerweft has no default one. Enter one that you trust under **Ustawienia → Sieć i prywatny DNS → Serwer STUN do połączeń bezpośrednich**. Its operator sees the public address and the time of each attempt, but no invitations, messages or files. Without STUN the feature works on a LAN or with public addresses.

Some routers and most mobile networks prevent such connections. The app then reports that no direct route exists. Use a relay in that case.

While the direct connection is active, all traffic with that computer uses it. If it breaks, ordinary paths stay off until you click **Przywróć zwykłe połączenie**. Pausing the network or closing the app ends it, and a new exchange is needed. File transfers resume.

## Two clients behind NAT with a relay

Suppose A and C can both reach B, but cannot accept connections from each other.

1. Pair A with C, A with B and C with B before separating them. B runs the ordinary Peerweft app and must remain online.
2. On each end of each pairing select the other computer and enable **Włącz mesh z tym urządzeniem** in **Internet, mesh i DNS**. Merely pairing a device never enables forwarding.
3. On B, select A and enable **Zezwól na przekazywanie przez ten komputer**. Repeat for C for the opposite direction. This authorizes requests coming from that neighbor. Forwarding can use bandwidth and reveal connection metadata.
4. On both clients, select B, supply its reachable data endpoint and enable **Włącz połączenie zwrotne**. Each client periodically establishes an outbound, authenticated standby connection to B. B can assign it to one incoming session. The client then replenishes the slot. There is no UDP hole punching.
5. On A select C. Send a test message and a file, check for the mesh indicator and inspect the first hop in the details panel. Try the opposite direction. If a direct connection succeeds it takes precedence.

## Routing rules

A new connection first tries the target directly. When that fails the client searches eligible neighbors, preferring a direct standby slot. Each forwarding node checks its incoming neighbor's permission and picks from its own opted-in paired devices. The destination must also trust and enable mesh for the original sender. Intermediates need only their adjacent pairings. For A → B → C → D, pair A with D and each adjacent pair. On B authorize forwarding from A and on C authorize it from B. Configure the reverse direction separately.

Blood validates a destination fingerprint, a request ID and a path containing at most five distinct senders. An intermediary never accepts a remote IP or arbitrary port as the forwarding target. Each node remembers up to 1,024 recent request IDs and limits concurrent routed sessions. A failed search can try another path. A new connection retries direct mode. In-flight streams cannot migrate. The file queue resumes interrupted transfers, while messages are not automatically replayed.

Each hop authenticates its neighbor. A second TLS connection inside the path authenticates the two paired endpoints. Relays see identifiers, timing and traffic volume. They can drop traffic. This is separate from application-level channel forwarding, where subscribers can still read messages. The map shows the first hop in device details, not a verified global topology. This overlay does not install a VPN interface or carry traffic for unrelated applications.

## Private names

- **Dostęp i kopie → Internet, mesh i DNS → Zmień nazwę DNS** assigns a local alias such as `studio`. The complete name is `studio.peerweft.home.arpa`. An empty alias restores the generated name. Aliases belong to the local profile.
- **Ustawienia → Sieć i prywatny DNS → Znajdź po nazwie DNS** selects a paired device even while the DNS listener is off.
- **Włącz DNS** starts an optional TCP and UDP responder at 127.0.0.1, port 53535 by default. Local programs that query it can read paired names and IDs. No OS settings change. Other zones are refused. Use a client that supports an explicit DNS port, or configure a separate conditional resolver for this zone.
- A and AAAA answers use only a direct address observed in the last 30 seconds after peer authentication. TXT returns the paired fingerprint. A mesh-only target has no directly usable address. An unknown name returns NXDOMAIN. Pausing refuses queries. Removing trust removes the record. Disabling DNS closes both sockets and clears the startup setting.

## Validation

Run `python -m unittest -v test_mesh`. The suite uses separate local profiles and actual sockets, including two forwarding nodes, a reverse connection, route failover, revocation and DNS over both transports. It does not certify performance on a real WAN. For field testing use two independent networks and a reachable third device, then repeat with each relay offline. Verify DNS refusal outside the private zone and check that disabling relay permission blocks new routed sessions.
