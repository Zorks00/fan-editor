# Using Fan Editor from the terminal

Everything the app can do, `fanedit` can do too. No desktop is needed, so it also works over
SSH. The background service (`faneditord`) does the actual work; `fanedit` talks to it.

Press **Tab** to complete commands, profile names and options (bash, zsh and fish; the
installer sets it up). In the terminal, `fanedit guide` shows a quick version of this page and
`man fanedit` the full manual.

## See what's happening

```bash
fanedit                    # status: profile, temperatures, fans, limits, battery
fanedit status --watch     # refresh every 2 seconds (Ctrl+C to stop)
fanedit status --json      # everything as JSON, for scripts
fanedit probe              # what this laptop supports (read-only, no service needed)
```

## Switch and manage profiles

```bash
fanedit profile list               # * marks the active profile
fanedit profile set Gaming         # switch
fanedit profile show Silent        # its fan curves, power limits and lighting
fanedit profile new Work --from Silent
fanedit profile rename Work Office
fanedit profile restore Silent     # back to Fan Editor's original Silent
fanedit profile delete Office
fanedit profile export Gaming gaming.json
fanedit profile import gaming.json --name "Friend's Gaming"
```

## Fan curves

A curve is up to 8 `temperature:percent` points. Fewer points are fine; the last one repeats.

```bash
fanedit fan show                               # both fans of the active profile
fanedit fan set cpu 45:0,60:30,75:60,85:90     # edit the active profile
fanedit fan set both 40:10,70:60,90:100 -p Gaming
fanedit fan firmware gpu                       # use the laptop's own GPU curve
```

Edits go to the **active** profile unless you add `--profile NAME` (`-p NAME`). If that profile
is active, the change applies right away.

## Power limits

```bash
fanedit power show                             # current values, allowed ranges, defaults
fanedit power set --pl1 45 --pl2 65 --pl3 80   # CPU sustained / short / fast boost (W)
fanedit power set --boost 15 --temp-target 80  # GPU Dynamic Boost (W), temperature target
fanedit power set --mode quiet                 # quiet, balanced or performance
fanedit power set --pl1 default                # back to the factory value
```

## Battery, keyboard, switching

```bash
fanedit battery            # current charge limit
fanedit battery 80         # stop charging at 80%
fanedit keyboard --color ff2a6d --mode breathing --speed slow --brightness 2
fanedit keyboard --off     # this profile stops changing the keyboard
fanedit auto on --ac Gaming --battery Silent   # switch when the charger changes
fanedit auto off
fanedit fnkey on           # Fn+F5 switches profiles
fanedit fnkey --map performance=Gaming --map quiet=Silent
```

## Other programs and safety

```bash
fanedit service status asusd    # is asusd running?
fanedit service stop asusd      # stop it
fanedit service start asusd     # turn it back on
fanedit reset                   # firmware fan curves and default power limits
```

## Colours and scripting

Colours appear only in a terminal. `--no-color` or the `NO_COLOR` environment variable turns them
off; `FORCE_COLOR=1` keeps them in pipes. For scripts, use `fanedit status --json` and
`fanedit profile list --names`.

## Tab-completion by hand

The installer sets this up. Without it:

```bash
fanedit completion bash > ~/.local/share/bash-completion/completions/fanedit
fanedit completion zsh > ~/.zfunc/_fanedit          # with fpath+=(~/.zfunc) in ~/.zshrc
fanedit completion fish > ~/.config/fish/completions/fanedit.fish
```
