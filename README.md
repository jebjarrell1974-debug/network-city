# Network City

Your home network as a little 3D city. Each machine is a city block, each busy program is a building, and it all moves live.

It starts with a made-up network, so you can look around before you connect anything.

## Three views

- **Process City:** taller buildings use more CPU and wider ones use more memory.
- **Live Map:** your machines as a 3D star. Lines get thicker as traffic grows, and dots run along them when data is moving.
- **Network Sound:** every machine has its own note, and it gets louder as traffic goes up.

Click a machine in one view and it's selected in the others too. You can also pause and slide back through the last 10 minutes.

## Try it

You need Python 3.10 or newer.

```bash
git clone https://github.com/jebjarrell1974-debug/network-city.git
cd network-city
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python server.py --demo
```

Open <http://localhost:7835>.

## Use your own machines

The live version runs on Linux and finds your machines through [Tailscale](https://tailscale.com).

1. Copy `config.example.json` to `config.json`.
2. List the Linux machines whose programs you want to see, with their Tailscale addresses and how you ssh to them.
3. Connect to each one by ssh once by hand, with a key, so it's trusted.
4. Run `python server.py` without `--demo`.

| Setting | What it does |
| --- | --- |
| `hosts` | Machines to read programs from, over ssh |
| `passive` | Machines to draw but never contact |
| `hidden` | Machines to leave out completely |
| `ssh_key` | The key to use, if it isn't your default one |
| `bind` | The address to serve on. It starts as this computer only |
| `allowed_origins` | Other web addresses allowed to show the live feed, if you use a proxy |

`passive` and `hidden` take an address or part of a machine's name. Your `config.json` stays out of git.

## What it touches

It only reads. It runs `tailscale status`, `tailscale ping` and `ps`, and looks at the network counters Linux already keeps. It doesn't capture packets, and it doesn't change anything.

**There's no login.** Anyone who can open the page can see your machine names, their addresses and what they're running. Keep it on your own computer or your private network, and never put it on the open internet.

## Good to know

- A machine that couldn't be read is drawn as a wire outline, so missing never looks like quiet.
- Programs are read once a minute. Each read opens a login on that machine, and doing it every few seconds fills up the system's session records.
- Windows and Mac machines show up on the map, but not their programs.

## Check it

```bash
.venv/bin/pip install pytest httpx
.venv/bin/python -m pytest
```

## Credits

- [three.js](https://threejs.org) 0.137.5 (MIT)
- [3d-force-graph](https://github.com/vasturiano/3d-force-graph) 1.73.0 by Vasco Asturiano (MIT)
- [Tone.js](https://tonejs.github.io) 14.7.77 by Yotam Mann (MIT)

Copies of all three are in `static/lib`, with their licenses.

This project isn't affiliated with Tailscale.

## License

MIT. See [LICENSE](LICENSE).
