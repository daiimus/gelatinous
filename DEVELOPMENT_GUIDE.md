# Development Guide

## Overview

This guide provides comprehensive information for developers working on the Gelatinous MUD project. It covers our development philosophy, coding standards, contribution guidelines, and best practices for maintaining the codebase.

## Development Philosophy

### Core Principles

**1. Roleplay-First Design**
- Every feature should enhance storytelling and character interaction
- Combat serves the narrative, not vice versa
- Player agency and meaningful choices are paramount
- Default to non-violent resolution when possible

**2. Evennia-Native Development**
- Leverage Evennia's built-in tools and patterns
- Follow platform conventions for Scripts, Handlers, and Commands
- Use Evennia's typeclass system effectively
- Maintain compatibility with Evennia's core functionality

**3. Clean Architecture**
- Modular design with clear separation of concerns
- Python best practices throughout the codebase
- Predictable structure for AI-assisted development
- Open source community standards

### Decision-Making Priority Order

When making technical decisions, follow this priority hierarchy:

1. **Python Best Practices** - Clean, readable, maintainable code
2. **Evennia Best Practices** - Platform-native development patterns
3. **AI-Driven Development** - Predictable structure for AI assistance
4. **Open Source Community** - Easy contribution and understanding

## Code Standards

### Python Coding Standards

**PEP 8 Compliance**
- Use 4 spaces for indentation (no tabs)
- Line length maximum of 88 characters (Black formatter standard)
- Use descriptive variable and function names
- Follow Python naming conventions (snake_case, PascalCase, etc.)

**Documentation Requirements**
```python
def example_function(param1: str, param2: int) -> bool:
    """
    Brief description of what the function does.
    
    Args:
        param1: Description of first parameter
        param2: Description of second parameter
        
    Returns:
        Description of return value
        
    Raises:
        ExceptionType: Description of when this exception is raised
    """
    pass
```

**Type Hints**
- Use type hints on new functions: parameters and return values
- Import types from `typing` module when needed
- Use `Optional` for parameters that can be None
- Document complex types clearly

### Diagrams in Specs

Use [Mermaid](https://mermaid.js.org/) (`` ```mermaid `` code fences) for all architectural, flow, sequence, and state diagrams. GitHub renders these natively.

**Use Mermaid for:**
- Architecture overviews, system flowcharts, state machines
- Data flow diagrams, dependency graphs, timelines/Gantt charts
- Sequence diagrams showing component interactions

**Keep plain code fences for:**
- In-game UI mockups (terminal output, ASCII art the player sees)
- Object hierarchy / data structure illustrations with attribute annotations
- Directory tree listings

```mermaid
graph LR
    A["Source System"] --> B{"Signal Bus"}
    B --> C["Layer"]
    C --> D[/"Score"\]
```

### Constants and Magic Numbers

**Constants System**
- All magic strings and numbers must be defined in appropriate constants files
- Use descriptive names that indicate purpose and context
- Group related constants together
- Include comments explaining non-obvious values

```python
# world/combat/constants.py
MSG_ATTACK_WHO = "Attack who?"
MSG_GRAPPLE_WHO = "Grapple whom?"
DEFAULT_GRIT = 1
FALL_EDGE_DIFFICULTY_DEFAULT = 8
```

**Avoiding Magic Numbers**
```python
# Bad
if roll_result >= 8:
    success = True

# Good
if roll_result >= constants.FALL_EDGE_DIFFICULTY_DEFAULT:
    success = True
```

### Error Handling

**Error Handling**
- Catch the specific exceptions an operation can raise, and let the unexpected surface
- A broad `except Exception` is only for a boundary where a failure in something optional must not break the thing that matters; mark it `# noqa: BLE001` with the reason on the same line (see `AGENTS.md`, Project Conventions)
- Log what was caught with enough context to find it
- Provide meaningful error messages to users

```python
from world.combat.constants import DEBUG_ERROR, DEBUG_TEMPLATE
from world.combat.debug import log_debug

try:
    result = risky_operation()
except SpecificException as e:
    log_debug(DEBUG_TEMPLATE, DEBUG_ERROR, f"Operation failed: {e}")
    caller.msg("Something went wrong. Please try again.")
    return False
```

**Debug Logging**
- Use consistent debug prefixes for different systems
- Include relevant context in log messages
- Keep the opt-in verbose outputs off in production (`SPLATTERCAST_LIVE`, `LLM_GM_DECISION_LOG`, Django's `DEBUG`); the combat audit log itself is always on

### Utility Functions

**Reusable Code**
- Extract common operations into utility functions
- Use the existing `world.combat.utils` module
- Create new utility modules for non-combat systems
- Document utility functions thoroughly

```python
# Simplified from world/combat/utils.py, whose version also returns
# `default` when the character has no attribute of that name
def get_numeric_stat(character, stat_name: str, default: int = 1) -> int:
    """
    Safely retrieve a numeric stat from a character.
    
    Args:
        character: The character object
        stat_name: Name of the stat to retrieve
        default: Default value if stat is invalid
        
    Returns:
        The stat value as an integer
    """
    stat_value = getattr(character, stat_name, default)
    return stat_value if isinstance(stat_value, (int, float)) else default
```

## Module Organization

### Combat Commands Structure

**File Organization**

`commands/combat/README.md` lists the command modules and what each one holds.

**Command Class Structure**
```python
class CmdExample(Command):
    """
    Brief description of what the command does.
    
    Usage:
        example <target>
        example/option <target>
    
    This command allows players to...
    """
    
    key = "example"
    aliases = ["ex"]
    locks = "cmd:all()"
    help_category = "Combat"
    
    def func(self):
        """Main command logic."""
        # Input validation
        if not self.args:
            self.caller.msg(constants.MSG_EXAMPLE_NO_TARGET)
            return
            
        # Business logic
        target = self.caller.search(self.args.strip())
        if not target:
            return
            
        # Execute action
        result = self.execute_example_action(target)
        
        # Provide feedback
        self.caller.msg(f"You example {target}.")
    
    def execute_example_action(self, target):
        """Separate business logic for testability."""
        # Actual implementation here
        pass
```

### World Systems Structure

**Combat System Organization**

Each module of `world/combat/` opens with a docstring saying what it holds. The File → Concept Map in `AGENTS.md` names the ones changed most often.

**Handler Pattern**
```python
class CombatHandler(DefaultScript):
    """
    Main combat handler following Evennia Script pattern.
    
    Manages combat state, turn processing, and cleanup.
    """
    
    def at_script_creation(self):
        """Initialize combat handler."""
        super().at_script_creation()
        # Setup code here
        
    def at_repeat(self):
        """Process combat turns."""
        # Main combat loop
        
    def at_stop(self):
        """Clean up when combat ends."""
        # Cleanup code here
```

## Testing Guidelines

### Unit Testing

**Test Structure**
```python
# Example: a test module for world/combat/utils.py
import unittest
from unittest.mock import Mock, patch
from world.combat.utils import get_numeric_stat

class TestCombatUtils(unittest.TestCase):
    def setUp(self):
        """Set up test fixtures."""
        self.mock_character = Mock()
        
    def test_get_numeric_stat_valid(self):
        """Test retrieving valid numeric stat."""
        self.mock_character.grit = 5
        result = get_numeric_stat(self.mock_character, "grit")
        self.assertEqual(result, 5)
        
    def test_get_numeric_stat_invalid(self):
        """Test retrieving invalid stat returns default."""
        self.mock_character.grit = "invalid"
        result = get_numeric_stat(self.mock_character, "grit", default=1)
        self.assertEqual(result, 1)
```

**Which Base Class**
- Pure logic with mocks, as above: `unittest.TestCase`
- Anything that creates or saves an object, account or script: `EvenniaTest` (or `django.test.TestCase`), which undoes its writes after each test. A plain `unittest.TestCase` does not: rows it writes stay for the rest of the run

**Test Coverage**
- Aim for >80% test coverage on critical systems
- Test both success and failure paths
- Mock external dependencies appropriately
- Write integration tests for complex workflows

**When a Green Run Means Nothing**

Each of these makes a test pass, or fail, for a reason that has nothing to do with the code under test:

- **A command typed for the test class's own characters does nothing.** Under `evennia test`, `self.char1.execute_cmd("get coin")` prints nothing, changes nothing and raises nothing. Drive a command with `EvenniaCommandTest.call(CmdFoo(), "args")`, or type it as a character the test creates itself with no account, which does run
- **The reply to a command that matched nothing repeats what was typed** (`Command 'wave slowly' is not available.`), so `assertIn("wave", out)` passes for a command that never ran. Assert on words the input did not contain
- **A bystander in a test hears no room broadcast.** `msg_room_identity` skips an observer that has no connected session and no `at_msg_receive` override, and the characters a test class provides have no session. Assert on the arguments handed to the broadcast, not on what a second character received
- **A `MagicMock` iterates as empty, and every attribute of it is truthy.** A fixture that sets the wrong attribute name still runs: the loop finds nothing and the flag reads as set. After repairing a mock fixture, break the code it covers and see the test fail
- **`mock.patch.object(settings, NAME, value, create=True)` can delete the setting for the rest of the run.** It did when nothing had read the setting before the patch. Use `django.test.override_settings` for settings
- **A command that belongs to an object in the room can go stale between tests.** Test objects reuse database ids, and the command can resolve against the object of an earlier test: the first test in a process passes and later ones are refused. `world/tests/test_a_keeper_eats_from_their_own_board.py` shows a way round it
- **An empty list of test modules runs the whole suite.** Check that the list is not empty before the run starts

The rule behind all of them: when a test shows that something does *not* happen, make sure the matching test that it *does* happen can fail.

### Tests on a pull request

Every pull request runs the game's tests on GitHub, and merges only when
they pass. Owner, 2026-11-19 (#3940), shown the two cases below with the
recommendation that both wait: "I agree with your recommendation."

- **Anything but a document changed:** the whole suite
  (`.github/workflows/tests.yml`), split into eight parts that run side by
  side.
- **Only documents changed:** the tests that read documents
  (`.github/workflows/tests-documents.yml`): the test modules that name the
  `"specs"` folder.

They run on a **clean install**: the Evennia version the game runs, default
settings, an in-memory test database, no live data, no model server and no
`secret_settings.py`. So a test must pass there. A run in the game's
container with `scripts/try_tests.sh` is the same kind of install:

- **Do not lean on `secret_settings.py`.** On a clean install the model is
  switched off. A test about a keeper with a voice states the switch
  (`patch("typeclasses.llm_npc.llm_enabled", return_value=True)`); left to
  the machine's settings it passes only where `secret_settings.py` switches
  the model on.
- **A test that renders a site page needs the static files collected.** The
  workflow runs `evennia collectstatic` before the suite.
- **The versions are written in the two workflow files.** When the game moves
  to a new Evennia version, or starts importing a new package, change them
  there in the same pull request.

The container is still where a change is tried before it is pushed (see
`AGENTS.md`, Project Layout & Deployment). The checks are the net under
that, not a replacement for it: the first run of the whole suite on GitHub
found a test that had been failing on master for 24 days because nothing
ran it.

### Manual Testing

**Test Scenarios**
- Create comprehensive test scenarios for combat features
- Test edge cases and error conditions
- Test against objects that already exist in the game, not only freshly created ones
- Test with multiple players and complex scenarios

### Proving a Change Works

A passing test run shows that the tests pass. These show that the change works:

1. **Play it.** A change a player can see or type is played in the running game once it is merged and reloaded, and is not called done before that: the command typed, the result read as a player reads it
2. **Use the route a player uses.** Check through the command and what it prints, not by calling the function underneath. A helper's default argument is not what its callers pass; a unit test builds the command class directly and never passes through the cmdset, where a clashing key or alias can replace a whole command; and most acts have more than one door (see `AGENTS.md`, Before Changing Code)
3. **A bug seen in the running game is fixed when the running game stops showing it.** Watch it across the time the bug took to show. Tests passing is not that
4. **No measurement without a control.** Before reporting what a probe found, show that the same probe reports the opposite on a case where the opposite is known to be true. A number that looks impossible means a broken probe, not a finding
5. **Say what a change touches.** A change to a test, a fixture or a harness says "test only, the game is unchanged". A change to the game says what a player will notice
6. **Keep unmerged files out of the live folder.** Tests run from a copy of the working tree (`scripts/try_tests.sh`); nothing is copied into the folder the running game loads its code from (see `AGENTS.md`, Project Layout & Deployment)

### Testing Inside the Live Game

The game a change is played in is the one people are playing. A test there is a guest:

- **Play in rooms that exist.** Do not dig rooms for a test
- **Bring your own cast.** Create throwaway characters and objects for the test. Do not move, change or kill the world's own NPCs to stage it, and never write to another person's character, for any reason
- **Find out what the test will set off before staging it.** A fight is reported as a crime: a witness may call it in on a radio band players listen to, and a security unit is sent. A death writes a world signal. What the world does in answer is the world's own doing, and players may see or hear it. Read the code path first, and get the owner's go for anything they would
- **Leave nothing behind.** Tear down by explicit id, after a dry run that lists what will go; never by name or prefix. That includes what the test caused elsewhere: world signals, incident records, and anything it wrote onto a world NPC (a memory of the throwaway character). Removing that residue is the one change to a world NPC a test makes. What a player's character recorded cannot be cleaned up, so stage the test where none will record it. Then log the test client out
- **A look at somebody else's state must not write.** Some reads decide something and store it: `get_display_name(looker)` can roll whether the looker sees through a disguise, and keeps the verdict. Pass `decided_only=True` to read without rolling, or do not look

## Contribution Guidelines

### Pull Request Process

**Before Submitting**
1. Ensure all tests pass
2. Update documentation for any changes
3. Follow the established code style
4. Add appropriate debug logging
5. When code is moved or renamed, repoint every caller and delete the old name in the same PR: no aliases, wrappers or re-exports left for callers (the ones already in the code are debt, not a pattern)
6. A name the database stores (a typeclass path, a prototype key, an attribute name) is still carried by live objects: migrate them in the same change, or keep the name and say why beside it

**Pull Request Description**
- Clearly describe what the PR does
- Explain why the change is needed
- List any breaking changes
- Include testing instructions
- Reference the issue it closes (`Closes #N`)

### Code Review Standards

**Review Checklist**
- [ ] Code follows established patterns
- [ ] Documentation is updated
- [ ] Tests are included and passing
- [ ] Error handling is appropriate
- [ ] Constants are used instead of magic values
- [ ] Utility functions are leveraged where appropriate

## Debugging and Troubleshooting

### Debug Infrastructure

**Logging System**
```python
from world.combat.constants import DEBUG_PREFIX_ATTACK, DEBUG_SUCCESS
from world.combat.debug import log_combat_action, log_debug

# Both write to server/logs/combat_audit.log. There are no log levels.
log_combat_action(caller, "attack", target=target, success=True, details="hit for 4")
log_debug(DEBUG_PREFIX_ATTACK, DEBUG_SUCCESS, "resolved against cover", character=caller)
```

**Debug Prefixes**
- Use consistent prefixes for different systems
- Include relevant context in debug messages
- Make debug messages searchable and filterable

### Common Issues and Solutions

**Stale NDB State**
- Problem: An `ndb` attribute set by one action is still there when the next one runs
- Solution: Clear it when the action ends: delete it (`delattr(obj.ndb, name)`) or set it to `None`. The code does both
- Best Practice: Test an NDB value with `is None`; `hasattr(obj.ndb, name)` is true for every name (see `AGENTS.md`, Typeclasses and Attributes)

**SaverList Corruption**
- Problem: SaverList objects becoming corrupted
- Solution: Use defensive copying and validation

**Handler Cleanup**
- Problem: Combat handlers not cleaning up properly
- Solution: Implement comprehensive cleanup in `at_stop()` method
- Best Practice: Use try-finally blocks for critical cleanup

## Performance Considerations

### Optimization Guidelines

**Efficient Algorithms**
- Avoid O(n²) operations in combat processing
- Use appropriate data structures for the task
- Cache expensive calculations when possible
- Minimize database queries in tight loops

**Memory Management**
- Clean up temporary objects promptly
- Use weak references where appropriate
- Avoid deep copying large data structures
- Monitor memory usage during development

### Monitoring and Profiling

Measure when there is a question to answer, and take the measurement out once it is answered: timers, memory probes and fault-handler hooks added to chase a problem do not stay in the game. The combat audit log is not that kind of instrumentation; it is always on.

## Future Development

Plans are not kept in this guide. What is built and in what order is in `specs/roadmaps/`; proposals are in `specs/proposals/`. `WORKFLOW.md` says which document may claim what.

## Resources and References

### Evennia Documentation
- [Evennia Official Documentation](https://www.evennia.com/docs/)
- [Evennia Command System](https://www.evennia.com/docs/latest/Components/Commands.html)
- [Evennia Scripts](https://www.evennia.com/docs/latest/Components/Scripts.html)

### Python Resources
- [PEP 8 Style Guide](https://peps.python.org/pep-0008/)
- [Python Type Hints](https://docs.python.org/3/library/typing.html)
- [Python Testing](https://docs.python.org/3/library/unittest.html)

### Project-Specific Documentation
- `README.md` - Project overview, architecture, and feature summary
- `AGENTS.md` - Agent operational reference: conventions, deploy workflow, file map
- `WORKFLOW.md` - Specs, roadmaps and issues: how work is classified, labelled and tracked
- `specs/COMBAT_SYSTEM.md` - Combat system documentation
- Module-specific README files

---

*This development guide is a living document that evolves with the project. When in doubt, follow the established patterns and ask for clarification. The goal is to maintain high code quality while preserving the project's roleplay-first philosophy.*
