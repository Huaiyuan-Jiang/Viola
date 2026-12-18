"""Remote control for the creator app: a loopback daemon (remote.server) that wraps the headless engine for a phone browser and for
other computers, with login (remote.auth), paired computers (remote.peers) and the Tailscale / Cloudflare ways out (remote.tunnels).
Run it with `python -B -m remote serve`."""
