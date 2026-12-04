# LendLib

A small library-loans backend.

| Module | Responsibility |
|---|---|
| `lendlib.catalogue` | titles (ISBN, media type) and physical copies (barcodes, status) |
| `lendlib.members` | members and membership policies (loan limit, loan period) |
| `lendlib.loans` | checkout, return (with fines) and renewal |
| `lendlib.fines` | late-return fines per started day and the fine ledger |
| `lendlib.holds` | first-come-first-served holds on titles |

## Rules

- The due date is the checkout time plus the member's loan period (standard 21 days, student 28,
  senior 28, staff 42). A renewal adds another loan period, counted from the current due date.
- Overdue loans cannot be renewed. Fines are charged per **started** day late, by media type.
- Time always comes from an injectable clock (`lendlib.clock.ManualClock` in tests).

## Development

```
python -m pytest -q
```
