## ADDED Requirements

### Requirement: Server file descriptor budget

The server CLI SHALL attempt to raise a finite soft open-file limit below 8192 to 8192 or the hard limit, whichever is lower. It MUST preserve the hard limit and any higher or unlimited soft limit. Startup MUST continue on hosts without resource limits or where the operation fails.

#### Scenario: Service manager starts the server with a low soft limit

- **WHEN** the server inherits a soft limit of 256 and an unlimited hard limit
- **THEN** it requests a soft limit of 8192 before starting the server
- **AND** the hard limit remains unlimited

#### Scenario: Host prevents raising the limit

- **WHEN** the hard limit is 1024 and the soft limit is 256
- **THEN** the requested soft limit is 1024
- **AND** a refused request does not prevent startup
