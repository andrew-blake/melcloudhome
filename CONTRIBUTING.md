# Contributing to MELCloud Home

Contributions are welcome, whether you're reporting bugs, proposing features, or submitting code changes.

## How to Contribute

### Reporting Bugs

Report bugs by [opening a new issue](https://github.com/andrew-blake/melcloudhome/issues/new).

**Security vulnerabilities:** Please follow the process in [SECURITY.md](SECURITY.md) instead of opening a public issue.

**Good bug reports include:**

- Summary and background
- Specific steps to reproduce
- What you expected vs what actually happened
- Diagnostics export from Home Assistant if relevant
- Notes on what you've tried

### Proposing Features and Non-Trivial Fixes

Open an issue first for anything beyond a typo or one-line fix — feature or bug fix, AI-assisted or not. This helps ensure the change aligns with the project's goals and avoids duplicate effort.

### Submitting Code

1. Fork the repository
2. Create a feature branch from `main` (we use GitHub Flow)
3. Make your changes
4. Run tests and code quality checks
5. Submit a pull request

**Branch naming:**

- `feat/description` - New features
- `fix/description` - Bug fixes
- `docs/description` - Documentation

### AI and Agent-Assisted Contributions

Much of this integration was built with AI tools, and AI-assisted PRs are welcome. What
matters is that you have a stake in the change: you use MELCloud Home, you own a unit it
affects, or you're working with someone who does. PRs from people working through open
issues across unrelated projects usually cost more to review and test than they give back,
and may be closed for that reason.

Make sure a human (you) has read and run the diff before submitting. As with any PR: it
should be worth more to the project than the time it takes to review, which usually isn't
true if an AI wrote most of it and nobody checked.

- Note AI/agent involvement in the PR description.
- Cite real evidence for API/device claims (cassette, HAR, hardware tested), as for any other contribution. A cassette or HAR alone isn't enough for a change that affects devices: see [Changes that affect devices](#changes-that-affect-devices).
- Keep to one open AI-assisted PR at a time so review stays manageable.
- `good first issue` / `help wanted` are for people learning the codebase — please
  tackle those yourself rather than via an agent.

Before opening a PR, a person must have reviewed the change. For a code change, `make all`
must also have passed locally, including the Docker integration tests. Running part of the
suite, or running it without Docker, doesn't count. If you can't do this, please comment on
the issue and leave the PR for someone who can.

PRs that don't meet this, or that look unsupervised (identical text posted across multiple
issues, stray agent-tooling files in the diff), are closed without a full review. You're
welcome to reopen once it's done.

[AGENTS.md](AGENTS.md) gives AI agents the same rules as direct instructions.

## Development Setup

**Prerequisites:**

- Python 3.13+
- [uv](https://github.com/astral-sh/uv) package manager
- Docker (required for code changes: the Home Assistant integration tests run in it)

**Setup:**

```bash
# Install dependencies
uv sync

# Install pre-commit hooks (commit-stage checks + pre-push block on main)
uv run pre-commit install

# Run all checks
make all
```

## Testing Requirements

All code changes require tests. See [docs/testing-best-practices.md](docs/testing-best-practices.md) for guidelines.

**Test your changes:** for a code change, `make all` must pass before you open a PR. It runs formatting, lint, type checks and every test suite, including the Home Assistant integration tests in Docker.

```bash
make all               # Required for code changes: everything, including the Docker integration tests
make test-api          # API unit tests only (native, fast, while you work)
```

**Integration tests:**

- Run in Docker container with Home Assistant dependencies
- Must follow HA testing patterns (see docs/testing-best-practices.md):
  - Test through `hass.states` and `hass.services` interfaces only
  - Mock the API client at the boundary
  - Never test internal coordinator implementation directly

**API tests with VCR cassettes:**

- API tests use pytest-recording to record/replay HTTP interactions
- Cassettes stored in `tests/api/cassettes/`
- Most tests work without real credentials (use existing cassettes)
- To record new cassettes: Set `MELCLOUD_USER` and `MELCLOUD_PASSWORD` environment variables
- **Note:** Be careful not to commit credentials in cassettes (library sanitises automatically)

### Changes that affect devices

A PR that changes what is sent to a unit, or how a unit's state is read, must be tested on real hardware before merge. A change that only reads still counts: an entity that changes state can trigger people's automations without anything being sent to the unit.

Put this evidence in the PR:

- the unit model tested on
- what was done, and what the unit and its entities did
- the log or diagnostics lines that show it

The tester can be you or someone who owns the unit, such as the person who reported the issue. A PR that changes device behaviour can be merged once it has been tested this way. Changes to docs, translations, tests or CI don't need hardware testing.

## Code Quality Standards

**Linting and formatting:**

- Ruff (formatting and linting)
- mypy (type checking with strict mode)
- Pre-commit hooks (run automatically on commit)

**Commands:**

```bash
make format        # Auto-format code
make lint          # Check for issues
make type-check    # Type checking
```

**Code coverage:**

- Minimum 70% patch coverage for PRs
- Codecov reports coverage on all pull requests
- Focus on testing public interfaces and integration points

## Pull Request Process

1. For a code change, run `make all` locally and make sure it passes. It runs the Home Assistant integration tests in Docker. Docs and translation changes don't need it
2. Update documentation if you've changed functionality
3. Include hardware evidence for any change that affects devices (see [Changes that affect devices](#changes-that-affect-devices))
4. Note AI/agent involvement in the PR description
5. CHANGELOG.md updates are not required (maintainer handles releases)
6. PRs must pass all CI checks:
   - Ruff formatting and linting
   - mypy type checking
   - API tests
   - Home Assistant integration tests
   - Code coverage (70% minimum for changed code)
   - HACS and Hassfest validation

**Commit messages:**

Use conventional commits format:

- `feat:` - New features
- `fix:` - Bug fixes
- `docs:` - Documentation changes
- `test:` - Test additions or changes
- `refactor:` - Code refactoring
- `chore:` - Maintenance tasks

Example: `feat: Add support for ATW heat pump devices`

## Documentation

**Key documentation:**

- **docs/api/** - API reference and endpoint documentation
- **docs/decisions/** - Architecture Decision Records (ADRs)
- **docs/research/** - Reverse engineering notes and findings
- **docs/testing-best-practices.md** - Home Assistant testing guidelines

ADRs document significant architectural decisions and their rationale. When making major architectural changes, consider adding an ADR.

**Translations** (`custom_components/melcloudhome/translations/`): keep every placeholder such as `{zone}` exactly as in `en.json`, or Home Assistant drops the string. "A/C fan" means the air conditioner's fan, not a room fan (ADR-025): HomeKit and voice users see this name without the rest of the device.

## API Discovery and Reverse Engineering

The MELCloud Home API was reverse engineered by capturing traffic from the official mobile app. This enables contributing device support without owning the hardware.

### Reverse Engineering Tools

**We provide specialized tools** for understanding API behavior without real devices:

- **mitmproxy** - Capture and inspect mobile app API traffic ([setup guide](tools/mitmproxy/README.md))
- **Chrome Local Overrides** - Inject captured API data into official web app
- **Request Proxying** - Capture control commands without affecting real hardware
- **Mock Server** - Simulate API responses for local testing

**Full guide:** [tools/reverse-engineering/README.md](tools/reverse-engineering/README.md) and [docs/research/REVERSE_ENGINEERING.md](docs/research/REVERSE_ENGINEERING.md)

### Contributing Without Hardware

**You can help add device support even if you don't own the device:**

1. User reports unsupported device (e.g., different Ecodan model)
2. They capture API traffic from the MELCloud Home mobile app (via [mitmproxy](tools/mitmproxy/README.md))
3. You use Chrome Local Overrides to inject that data
4. Observe official web app behavior
5. Document API structure and mappings
6. Implement integration support
7. Before merge, the person with the device tests the change on it (see [Changes that affect devices](#changes-that-affect-devices))

**See:** [Workflow 1 in REVERSE_ENGINEERING.md](docs/research/REVERSE_ENGINEERING.md#workflow-1-add-support-for-user-reported-device)

### Adding New Device Types

If you're adding support for new device types (e.g., ERV ventilators):

1. Capture API traffic from official mobile app ([mitmproxy setup](tools/mitmproxy/README.md))
2. Use reverse engineering tools to understand API
3. Document request/response patterns
4. Implement corresponding client methods
5. Add tests with VCR cassettes

**Tools:**

- mitmproxy for mobile app traffic capture ([setup guide](tools/mitmproxy/README.md))
- Mock server for testing
- pytest-recording (VCR) for API tests

## Adding Device Support

If you've tested the integration with hardware not listed in [SUPPORTED_DEVICES.md](SUPPORTED_DEVICES.md), please submit a PR with:

- Indoor unit model number
- WiFi adapter model
- Configuration notes (single-split, multi-split, etc.)
- Any quirks or limitations observed

**For new device types (ATW, ERV):**

- Document API endpoints used
- Add corresponding data models:
  - Shared models: `api/models.py` (Building, UserContext, etc.)
  - Device-specific: `api/models_ata.py` or `api/models_atw.py`
- Implement platform files (e.g., water_heater.py for ATW)
- Add integration tests
- Update SUPPORTED_DEVICES.md

## License

By contributing, you agree that your contributions will be licensed under the MIT Licence.

## Questions?

Open an issue or discussion if you have questions about contributing.
