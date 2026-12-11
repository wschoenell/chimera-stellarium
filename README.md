# Stellarium

Chimera controller for Stellarium telescope control

This is a plugin for the [Chimera observatory control system](https://github.com/astroufsc/chimera)
that shows the telescope position in [Stellarium](https://stellarium.org/) and slews
it to the objects you select there.

![image](./chimera-stellarium.gif)

## Installation

```bash
pip install -U git+https://github.com/astroufsc/chimera-stellarium.git
```

## Configuration Example

Add the following to your `chimera.config` file:

```yaml
controllers:
    - name: stellarium
      type: Stellarium
      telescope: /Telescope/0         # Optional if you have only one telescope.
      position_update_frequency: 1    # Optional, times per second. Default: 1 Hz.
      hostname: localhost             # Host/IP to listen for connections. Default: localhost
      port: 10001                     # Port to listen for connections. Default: 10001
```

The controller serves one Stellarium at a time: a new connection replaces the previous one.

## Stellarium Configuration

In [Stellarium](https://stellarium.org/), add a telescope:

- Open the Configuration window (press F2);
- Go to the Plugin tab;
- Select "Telescope Control" from the list;
- Check the "Load at startup" option;
- Exit Stellarium. Open it again;
- Back on the Telescope Control tab under Configuration window, click configure, then on Add;
- Select External Software type, choose a name (e.g. `chimera`) and set the coordinates to J2000. Optionally set to start/connect at startup.

![image](docs/images/img1.png)

- Then, skip the device settings tab and type the connection settings with the host (which by default is `localhost`) and the port (which by default is `10001`).

![image](docs/images/img2.png)

- Click on connect and, if successful, you should see the `Connected` status on the telescopes dialog:

![image](docs/images/img3.png)

- To move the telescope, go to the main window, select the desired star and press Ctrl+0, which is the shortcut for the first configured telescope. Select current object or to slew to the selected object and then in Slew.

![image](docs/images/img4.png)

- You should see where your telescope is pointing to on the Stellarium sky-map.

![image](docs/images/img5.png)

For more on the Telescope Control plugin: <https://stellarium.org/doc/head/group__telescopeControl.html>

## Development

### Setup Development Environment

```bash
# Clone the repository
git clone https://github.com/astroufsc/chimera-stellarium.git
cd chimera-stellarium

# Install dependencies
uv sync

# Install pre-commit hooks
uv run pre-commit install --install-hooks
```

### Running Tests

```bash
uv run pytest
```

### Code Quality

This project uses:
- [Ruff](https://docs.astral.sh/ruff/) for linting and formatting
- [pre-commit](https://pre-commit.com/) for automated checks

```bash
# Run linter
uv run ruff check

# Run formatter
uv run ruff format

# Run all pre-commit hooks
uv run pre-commit run --all-files
```

## License

GPL-2.0-or-later

## Contact

For more information, contact us on chimera's discussion list:
https://groups.google.com/forum/#!forum/chimera-discuss

Bug reports and patches are welcome and can be sent over our GitHub page:
https://github.com/astroufsc/chimera-stellarium
