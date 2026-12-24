---
name: generalized-testing
description: "Generate comprehensive, systematic test suites for any system component using a structured test design methodology. Creates tests that catch real bugs through state lifecycle, integration, and consistency testing."
---

# Generalized Test Suite Generation

## Overview

Generate comprehensive test suites for any system component by systematically analyzing failure modes, state transitions, and integration points. This methodology is derived from the successful modal state management test suite that caught routing consistency bugs.

## The Process

### 1. Understanding the Component

**Analyze the system you're testing:**
- Read the production code to understand behavior
- Identify state variables and flags
- Map out decision points and routing logic
- Review recent bug fixes for patterns

**Ask clarifying questions:**
- What are the critical behaviors this component must maintain?
- What state does it manage?
- How does it interact with other components?
- What bugs have occurred recently?

### 2. Test Architecture Planning

Use the recommendations below as defaults. Ask only about a material decision the available context and project rules cannot resolve; batch remaining questions instead of asking sequentially.

1. **Test Organization**: Single file, modular by concern, or hybrid with base class?
   - Recommend: Hybrid (base class + specialized files) for code reuse

2. **Test Data Strategy**: Factory functions, builder pattern, or fixture dataclasses?
   - Recommend: Fixture dataclasses for declarative, parametrized testing

3. **Component Coverage**: Which components/subsystems to prioritize?
   - Recommend: Start focused on problem areas, design for extensibility

4. **Assertion Strategy**: Direct assertions, snapshot-based, or custom semantic helpers?
   - Recommend: Custom semantic helpers for readability and maintenance

5. **Test Execution Level**: Pure unit tests, integration via public APIs, or hybrid?
   - Recommend: Integration tests for catching real interaction bugs

6. **Advanced Testing**: Include property-based tests now or later?
   - Recommend: Start without, document opportunities for later

### 3. Test Categories to Design

**State Lifecycle Tests**
- Initial state → Active state → Complete/Cancel state
- Flag clearing when new conditions trigger
- Stale flag removal (not just setting to False)
- Sequential operations maintaining clean state

**Cross-Component Interaction Tests**
- Component A exit cleans up flags from Component B
- Component B activation with stale flags from Component A
- Priority ordering when multiple conditions exist

**Logic Consistency Tests**
- Compare decision point A vs decision point B
- Ensure all code paths use identical checks
- Detect drift between parallel implementations

**Property-Based Invariants** (document for later)
- At most one component active at a time
- Mutually exclusive conditions
- State cleanup always completes

### 4. Creating the Test Suite

**File Structure Pattern:**
```
tests/
├── test_<component>_base.py           # Base class + fixtures + assertions
├── test_<component>_lifecycle.py      # State transition tests
└── test_<component>_integration.py    # Cross-component + consistency tests
```

**Base Class Components:**
```python
@dataclass
class TestScenario:
    name: str
    initial_state: dict
    action: Callable | str
    expected_state: dict
    description: str = ""

class TestBase(unittest.TestCase):
    # Custom assertion helpers (semantic)
    def assert_no_component_active(self, state): ...
    def assert_only_component_active(self, state, name): ...
    def assert_stale_flags_cleared(self, state, component): ...
    def assert_logic_consistency(self, state, action): ...

    # Scenario execution
    def run_scenario(self, scenario: TestScenario): ...

    # Test fixtures
    def create_base_state(self, **kwargs): ...
```

**Test Pattern:**
```python
def test_<bug_or_behavior_description>(self):
    """
    BUG FIX TEST or BEHAVIOR TEST:
    Clear description of what this verifies and why it matters.
    """
    scenario = TestScenario(
        name="descriptive_name",
        initial_state=self.create_base_state(...),
        action="user_action" or callable,
        expected_state={...},
        description="Why this test matters"
    )
    self.run_scenario(scenario)
```

### 5. Validation

**Tests must:**
- ✅ Pass with current correct code
- ❌ Fail if we revert recent bug fixes
- ✅ Use integration-level testing (public APIs)
- ✅ Have clear, informative failure messages
- ✅ Be maintainable and well-documented

**Run tests and verify:**
```bash
pytest tests/test_<component>_*.py -v
```

## Example: Modal State Management Tests

**Context**: Modal routing system with character creation, level-up, and campaign upgrade modals.

**Bugs Found**:
- Stale `level_up_in_progress=False` blocking future level-ups
- `character_creation_in_progress` not cleared on level-up exit
- Routing and injection logic using different active detection

**Test Suite Created**:
- 22 tests across 3 files
- 6 custom semantic assertions
- Dataclass-driven scenarios
- All tests pass, would have caught all 3 bugs

**Files**:
- `test_modal_base.py`: Base class, fixtures, assertions
- `test_modal_state_lifecycle.py`: 11 state transition tests
- `test_modal_integration.py`: 11 cross-modal and consistency tests

## When NOT to use

Simple, well-tested or stateless components, and systems that already have comprehensive tests.
