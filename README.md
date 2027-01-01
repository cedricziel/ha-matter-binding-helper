# Matter Binding Helper for Home Assistant

A Home Assistant custom integration that provides a user interface for managing Matter device bindings through the official Matter server.

![The overview screen](docs/img/overview.png)

## Features

- **View Bindings**: List all existing Matter bindings between devices with cluster details
- **Create Bindings**: Set up new bindings with smart recommendations and compatibility checking
- **Delete Bindings**: Remove existing bindings
- **Binding Recommendations**: Automatic suggestions for compatible device bindings
- **Matter Groups as Entities**: Each Matter group becomes a light or switch entity usable in scenes and automations
- **Automation Templates**: Pre-built automation templates for common scenarios (switches, buttons, etc.)
- **Telemetry**: Optional anonymous device telemetry to improve Matter ecosystem understanding

## What are Matter Bindings?

Matter bindings allow devices to communicate directly with each other without going through a central controller. For example, you can bind a Matter switch to a Matter light, allowing the switch to control the light directly - even if your Home Assistant server is offline.

## Requirements

- Home Assistant 2024.1.0 or newer
- Matter integration configured and running
- At least two Matter devices (for creating bindings)

## Installation

### HACS (Recommended)

1. Open HACS in Home Assistant
2. Click on "Integrations"
3. Click the three dots in the top right and select "Custom repositories"
4. Add this repository URL and select "Integration" as the category
5. Click "Add"
6. Search for "Matter Binding Helper" and install it
7. Restart Home Assistant

### Manual Installation

1. Download **`matter_binding_helper.zip`** from the assets of the [latest release](https://github.com/cedricziel/ha-matter-binding-helper/releases/latest).
   Don't use the "Source code" archives: they don't contain the built panel, and the sidebar panel fails with "Unable to load custom panel".
2. Extract the zip into `custom_components/matter_binding_helper/` in your Home Assistant config directory. The zip contains the integration files directly, without a parent folder.
3. Restart Home Assistant

## Configuration

1. Go to **Settings** > **Devices & Services**
2. Click **Add Integration**
3. Search for "Matter Binding Helper"
4. Follow the setup wizard

After configuration, a new "Matter Bindings" panel will appear in your Home Assistant sidebar.

### Group Entities

Every Matter group created in the panel is also exposed as a Home Assistant entity, so you can use it in scenes, scripts and automations:

- **Light groups** (On/Off + Level/Color, and untyped groups) become a `light` entity with on/off and transition. The entity supports brightness if the group includes Level Control or an available member can dim. It supports color if any member does.
- **Plug groups** (On/Off only) become a `switch` entity.
- Window-covering groups are not exposed yet.

Entities are named after the group, appear as soon as a group is created and disappear when it is deleted; no restart is needed. The `entity_id` attribute lists the member entities and `matter_group_id` the Matter group id.

The group sends each command to its members' existing Matter entities, with one service call per domain. This is not a Matter groupcast yet: the Matter server client offers no group command, so Home Assistant still addresses each member individually.

A Matter light group combines its members' states like a Home Assistant light group:

- The group is on if any member is on.
- For brightness and each color value, the group averages only the values that members report while on.
- The group supports color or color temperature if any member does. Home Assistant converts the value to a mode each member supports and omits it for members that support neither.

Group entities can be turned off under **Settings** > **Devices & Services** > **Matter Binding Helper** > **Configure** > *Create entities for Matter groups*. They are not created in demo mode.

## Development

### Quick Start with Docker Compose (Recommended)

The easiest way to develop is using Docker Compose:

```bash
# Start Home Assistant with the component mounted
make start

# Or with frontend hot-reload
make dev
```

Home Assistant will be available at http://localhost:8123

The stack runs the [matter.js Matter server](https://github.com/matter-js/matterjs-server)
(`matter-server` service, `ws://localhost:5580/ws`), the server Home Assistant now
uses. To develop against the legacy python-matter-server instead, run
`make start-python`. It uses the same port, so it replaces matter.js, and it
keeps its own data volume. `make start` switches back.

### Available Make Commands

```bash
make help              # Show all commands
make start             # Start HA + matter.js Matter server (builds frontend first)
make start-python      # Same, with the legacy python-matter-server instead
make stop              # Stop all containers
make restart           # Restart HA (picks up Python changes)
make logs              # Show HA logs
make logs-component    # Show only Matter Binding Helper logs
make frontend-watch    # Watch frontend for changes
make dev               # Start HA + frontend watch mode
make clean             # Clean everything
```

### Manual Setup

#### Prerequisites

- Python 3.11+ (3.14.2+ for the optional full Home Assistant env)
- Node.js 24+ (CI and release builds use Node 24)
- Docker & Docker Compose (for containerized development)

#### Backend Setup

```bash
# Create virtual environment
python -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate

# Install lint + test dependencies
pip install -r requirements_dev.txt
```

`make venv` does the same in `.venv`, and `make test` / `make lint` use it.
Home Assistant itself (`requirements.txt`) is **not** part of that env. It needs
Python 3.14.2+ and isn't required by the unit tests. For a full env with HA installed
(IDE completion), use `make venv-ha` (set `HA_PYTHON=/path/to/python3.14` if
`python3.14` isn't on your PATH).

#### Frontend Setup

```bash
cd frontend

# Install dependencies
npm install

# Build for development (with watch)
npm run watch

# Build for production
npm run build
```

### Project Structure

```
ha-matter-binding-helper/
├── custom_components/
│   └── matter_binding_helper/
│       ├── __init__.py          # Integration setup
│       ├── manifest.json        # Integration manifest
│       ├── const.py             # Constants
│       ├── api.py               # WebSocket API
│       ├── matter_client.py     # Re-export facade for matter/
│       ├── matter/              # Matter operations (nodes, bindings, ACL, groups, ...)
│       ├── config_flow.py       # Configuration flow
│       ├── frontend/            # Built frontend assets
│       └── translations/        # Localization files
├── frontend/
│   ├── src/                     # Frontend source code
│   ├── package.json
│   └── rollup.config.js
└── hacs.json                    # HACS configuration
```

## WebSocket API

The integration exposes several WebSocket commands:

| Command | Description |
|---------|-------------|
| `matter_binding_helper/list_nodes` | List all Matter nodes |
| `matter_binding_helper/list_bindings` | List bindings for a node/endpoint |
| `matter_binding_helper/create_binding` | Create a new binding |
| `matter_binding_helper/delete_binding` | Delete an existing binding |
| `matter_binding_helper/list_groups` | List Matter groups |

## Contributing

Contributions are welcome! Please feel free to submit a Pull Request.

## License

MIT License - see LICENSE file for details.

## Acknowledgments

- [Home Assistant](https://www.home-assistant.io/) - The home automation platform
- [matter.js Matter server](https://github.com/matter-js/matterjs-server) - The Matter server for Home Assistant
- [python-matter-server](https://github.com/home-assistant-libs/python-matter-server) - The original (now archived) Matter server for Home Assistant
