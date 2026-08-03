"""Satisfy the target's CHECK constraints where the answer is derivable.

A new version adds rules the old one did not have, and the old database's data predates
them. `mail_channel` in v16 says `channel_type = 'channel' OR group_public_id IS NULL`,
while v12 set `group_public_id` on every channel. `res_users` says
`notification_type = 'email' OR NOT share`, while v12 let a portal user keep an inbox.
Neither source row is wrong - the rule changed. But one such row fails the whole table,
so a target ends up holding the template's own rows and none of the customer's, and the
message names a constraint rather than what to do about it.

Hand-writing a transformation per table answers one table. The rule itself carries the
answer, so this reads it:

    CHECK (A OR B)

A row that fails has A and B both false. To satisfy it without inventing anything, take
whichever side is a *direct assignment*:

    ... OR X IS NULL        ->  set X to NULL
    ... OR X = 'literal'    ->  set X to that literal

Both are safe in the only way that matters: the value being replaced has no meaning
under the new rule. `group_public_id` on a `chat` is never read by v16; `inbox` on a
user with no inbox was already inert.

One rule stands alone rather than as a disjunction and is still repairable:

    CHECK (X NOT LIKE '% %')  ->  set X to its value with the spaces removed

It names no value to write, but the value it objects to is still the value to keep,
minus the character it forbids. v13 added exactly this to `ir_model_data.name` because
an external id is referenced as `module.name` and a space breaks the reference; the
spaces in a v12 database are typos in module XML, not information. It is written
generally - any table, any column with that constraint.

Everything else is left alone, deliberately:

    ... OR X IS NOT NULL    -  would mean inventing a value
    ... OR NOT flag         -  would reclassify the record (a share user is not made
                               internal to satisfy a notification rule)
    ... OR X <> 'literal'   -  any of a thousand values would do; none is *the* answer
    anything with AND, ANY(ARRAY[...]), or a function call - not parsed at all

Those still fail, and should: an error naming a constraint nobody can satisfy
automatically is honest, while a guess would be silent damage.

Nothing here is specific to a table, a module or a version pair. It reads
`pg_get_constraintdef` from whatever database it is pointed at.
"""

import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

#: `(col)::text = 'value'::text`, or plain `col = 'value'`.
EQ = re.compile(r"^\(?(?:\()?(?P<col>\w+)\)?(?:::\w+)?\s*=\s*'(?P<lit>[^']*)'(?:::[\w ]+)?\)?$")
IS_NULL = re.compile(r"^\(?(?P<col>\w+)\s+IS\s+NULL\)?$", re.I)
IS_NOT_NULL = re.compile(r"^\(?(?P<col>\w+)\s+IS\s+NOT\s+NULL\)?$", re.I)
NOT_COL = re.compile(r"^\(?NOT\s+(?P<col>\w+)\)?$", re.I)
TRUTHY = re.compile(r"^\(?(?P<col>\w+)\)?$")
NE = re.compile(r"^\(?(?:\()?(?P<col>\w+)\)?(?:::\w+)?\s*<>\s*'(?P<lit>[^']*)'(?:::[\w ]+)?\)?$")
#: `(name)::text !~~ '% %'::text` - Postgres's rendering of NOT LIKE '% %'.
NO_SPACES = re.compile(
    r"^\(?(?:\()?(?P<col>\w+)\)?(?:::\w+)?\s*(?:!~~|NOT\s+LIKE)\s*'% %'(?:::[\w ]+)?\)?$",
    re.I,
)


@dataclass(frozen=True)
class Atom:
    """One side of a disjunction: what it tests, and whether it can be made true."""

    kind: str          # eq | ne | is_null | is_not_null | not_col | truthy | no_spaces
    column: str
    literal: Optional[str] = None

    def holds(self, row: Dict[str, Any]) -> Optional[bool]:
        """True/False, or None when the row does not carry the column."""
        if self.column not in row:
            return None
        value = row[self.column]
        if self.kind == "no_spaces":
            return value is None or " " not in str(value)
        if self.kind == "is_null":
            return value is None
        if self.kind == "is_not_null":
            return value is not None
        if self.kind == "not_col":
            return not bool(value)
        if self.kind == "truthy":
            return bool(value)
        if value is None:
            # NULL = 'x' is NULL, which a CHECK treats as satisfied. Say so rather
            # than reading it as False and repairing a row that is already legal.
            return True
        if self.kind == "eq":
            return str(value) == self.literal
        if self.kind == "ne":
            return str(value) != self.literal
        return None

    @property
    def assignment(self) -> Optional[Tuple[str, Any]]:
        """The value to write to make this side true, if there is exactly one."""
        if self.kind == "is_null":
            return (self.column, None)
        if self.kind == "eq":
            return (self.column, self.literal)
        return None

    def derive(self, row: Dict[str, Any]) -> Optional[Tuple[str, Any]]:
        """A repair computed from the row's own value, rather than a fixed one.

        `NOT LIKE '% %'` says only what is forbidden, so there is no single literal to
        write - but the value the rule objects to is still the value to keep, minus the
        spaces. Odoo's own upgrade does the same to external ids: the space is a typo in
        a module's XML, not information.
        """
        if self.kind != "no_spaces" or self.column not in row:
            return None
        value = row[self.column]
        if value is None or " " not in str(value):
            return None
        return (self.column, str(value).replace(" ", ""))


@dataclass(frozen=True)
class CheckRule:
    name: str
    atoms: Tuple[Atom, ...]

    def holds(self, row: Dict[str, Any]) -> Optional[bool]:
        """None when any atom is undecidable and none of the others is true.

        A column missing from the row takes the table's own default, which is not
        knowable here - so the rule is skipped rather than guessed at.
        """
        undecidable = False
        for atom in self.atoms:
            verdict = atom.holds(row)
            if verdict is True:
                return True
            if verdict is None:
                undecidable = True
        return None if undecidable else False

    def repair(self, row: Dict[str, Any]) -> Optional[Tuple[str, Any]]:
        """The one change that satisfies this rule, or None if there is no safe one.

        `IS NULL` is preferred over a literal: clearing a value the rule says must not
        be there changes less than writing one in. A repair derived from the row's own
        value comes last, since it is the only one that keeps the value at all.
        """
        for wanted in ("is_null", "eq"):
            for atom in self.atoms:
                if atom.kind == wanted and atom.column in row:
                    return atom.assignment
        for atom in self.atoms:
            derived = atom.derive(row)
            if derived is not None:
                return derived
        return None


def _split_or(expression: str) -> List[str]:
    """Split on OR at the top level only, so `(a AND b) OR c` is not torn apart."""
    parts, depth, current = [], 0, []
    i = 0
    while i < len(expression):
        char = expression[i]
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        if depth == 0 and expression[i:i + 4].upper() == " OR ":
            parts.append("".join(current))
            current = []
            i += 4
            continue
        current.append(char)
        i += 1
    parts.append("".join(current))
    return [p.strip() for p in parts if p.strip()]


def _strip_wrapping(text: str) -> str:
    """Remove parentheses that wrap the whole expression."""
    text = text.strip()
    while text.startswith("(") and text.endswith(")"):
        depth = 0
        for i, char in enumerate(text):
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
                if depth == 0 and i < len(text) - 1:
                    return text  # the parens close early: not a wrapper
        text = text[1:-1].strip()
    return text


def _atom(text: str) -> Optional[Atom]:
    text = _strip_wrapping(text)
    for pattern, kind in (
        (NO_SPACES, "no_spaces"),
        (IS_NOT_NULL, "is_not_null"),
        (IS_NULL, "is_null"),
        (NOT_COL, "not_col"),
        (EQ, "eq"),
        (NE, "ne"),
    ):
        match = pattern.match(text)
        if match:
            return Atom(kind, match.group("col"), match.groupdict().get("lit"))
    match = TRUTHY.match(text)
    if match and match.group("col").upper() not in {"NULL", "TRUE", "FALSE"}:
        return Atom("truthy", match.group("col"))
    return None


def parse_check(name: str, definition: str) -> Optional[CheckRule]:
    """Parse `CHECK (...)` into a rule, or None when it is not a plain disjunction."""
    body = definition.strip()
    if not body.upper().startswith("CHECK"):
        return None
    body = _strip_wrapping(body[len("CHECK"):])

    sides = _split_or(body)
    if len(sides) == 1:
        # A single-atom check normally has no alternative to satisfy - except one that
        # forbids a character, where the repair is the value without it.
        only = _atom(sides[0])
        return CheckRule(name, (only,)) if only and only.kind == "no_spaces" else None

    atoms = []
    for side in sides:
        atom = _atom(side)
        if atom is None:
            return None  # one unparseable side makes the whole rule unsafe to act on
        atoms.append(atom)
    return CheckRule(name, tuple(atoms))


async def fetch_check_rules(db, table: str) -> List[CheckRule]:
    """Every CHECK on `table` this module can act on, read once per migration."""
    rows = await db.fetch(
        """
        SELECT conname, pg_get_constraintdef(oid) AS def
        FROM pg_constraint
        WHERE contype = 'c' AND conrelid = $1::regclass
        """,
        table,
    )
    rules = []
    for row in rows:
        rule = parse_check(row["conname"], row["def"])
        if rule and any(a.assignment or a.kind == "no_spaces" for a in rule.atoms):
            rules.append(rule)
    return rules


def conform_row(
    values: Dict[str, Any], rules: List[CheckRule]
) -> Tuple[Dict[str, Any], List[str]]:
    """Apply the derivable repairs. Returns the row and the constraints it needed."""
    repaired: List[str] = []
    for rule in rules:
        if rule.holds(values) is not False:
            continue
        assignment = rule.repair(values)
        if assignment is None:
            continue  # nothing safe to do - let Postgres report it
        column, value = assignment
        values[column] = value
        repaired.append(rule.name)
    return values, repaired
