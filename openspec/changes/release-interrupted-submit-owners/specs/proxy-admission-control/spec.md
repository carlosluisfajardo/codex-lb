## ADDED Requirements

### Requirement: Interrupted bridge submission returns unused ownership

A bridge submit interrupted before dispatch MUST return its own unused retry probe, gate, admission, queue position and idle stream lease even when a separate cleanup step fails. Cleanup MUST preserve the first error or otherwise propagate cancellation. A failed send attempt MUST NOT be interpreted as proof that no frame was sent.

#### Scenario: Interrupted cleanup
- **GIVEN** a request that has not attempted dispatch
- **WHEN** queue detachment, rollback or account release is interrupted
- **THEN** independent cleanup finishes and the original failure is propagated

#### Scenario: Another turn or attempted send still owns the probe
- **GIVEN** a new probe claim or an upstream send attempt
- **WHEN** submit cleanup runs
- **THEN** that live probe stays claimed
