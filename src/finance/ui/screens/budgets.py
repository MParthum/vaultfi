from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, DataTable, Input, Select, Static

from finance.services.budget import (
    MATCH_TYPE_MERCHANT,
    MATCH_TYPE_PLAID_CATEGORY,
    create_budget,
    create_budget_mapping,
    delete_budget_mapping,
    generate_budgets,
    list_budget_mappings,
    list_budgets,
    regenerate_budgets,
    update_budget_mapping,
)
from finance.ui.demo import display_cents

_MATCH_TYPE_OPTIONS = [
    ("Merchant contains", MATCH_TYPE_MERCHANT),
    ("Plaid category", MATCH_TYPE_PLAID_CATEGORY),
]

_MATCH_TYPE_LABELS = {value: label for label, value in _MATCH_TYPE_OPTIONS}


def _select_is_empty(value: object) -> bool:
    return value is None or value is Select.NULL


class BudgetsPanel(Vertical):
    def __init__(self, session_key: bytes, *, demo_mode: bool = False) -> None:
        super().__init__()
        self.session_key = session_key
        self.demo_mode = demo_mode
        self._rule_ids: list[int] = []
        self._editing_rule_id: int | None = None

    def compose(self) -> ComposeResult:
        yield Static("Monthly Budgets", classes="section-title")
        with Horizontal(id="budgets-toolbar"):
            yield Button("Generate from Spending", id="generate-budgets", classes="-primary")
            yield Button("Add Category", id="toggle-add-budget")
        yield Static("", id="budget-summary", classes="budget-summary")
        with VerticalScroll(id="budgets-scroll"):
            yield Vertical(id="budget-list")
            with Vertical(id="add-budget-form"):
                yield Static("New Budget Category", classes="section-title")
                with Horizontal():
                    yield Input(placeholder="Category name", id="budget-name")
                    yield Input(placeholder="Monthly limit (e.g. 500)", id="budget-limit")
                    yield Button("Save", id="add-budget", classes="-primary")
                    yield Button("Cancel", id="cancel-add-budget")
            yield Static("Budget Rules", classes="section-title")
            yield Static(
                "Rules auto-assign transactions to budgets. Merchant rules match when the "
                "merchant name contains your text; category rules match the Plaid category exactly.",
                classes="budget-rules-hint",
            )
            yield DataTable(id="budget-rules-table", zebra_stripes=True, cursor_type="row")
            with Horizontal(id="budget-rules-toolbar"):
                yield Button("Add Rule", id="toggle-add-rule", classes="-primary")
                yield Button("Edit Rule", id="edit-rule", disabled=True)
                yield Button("Delete Rule", id="delete-rule", classes="-danger", disabled=True)
            with Vertical(id="budget-rule-form"):
                yield Select(
                    _MATCH_TYPE_OPTIONS,
                    prompt="Match type *",
                    id="rule-match-type",
                    allow_blank=True,
                )
                yield Input(
                    placeholder="Match value (merchant text or Plaid category) *",
                    id="rule-match-value",
                )
                yield Select([], prompt="Budget category *", id="rule-budget", allow_blank=True)
                with Horizontal():
                    yield Button("Save Rule", id="save-rule", classes="-primary", disabled=True)
                    yield Button("Cancel", id="cancel-rule")

    def on_mount(self) -> None:
        self.query_one("#add-budget-form", Vertical).display = False
        self.query_one("#budget-rule-form", Vertical).display = False
        self.refresh_data()

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "rule-match-value":
            self._update_save_rule_state()

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id in {"rule-match-type", "rule-budget"}:
            self._update_save_rule_state()

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        if event.data_table.id == "budget-rules-table":
            self._update_rule_toolbar_state()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "toggle-add-budget":
            self._show_add_budget_form()
        elif event.button.id == "cancel-add-budget":
            self._hide_add_budget_form()
        elif event.button.id == "add-budget":
            self._add_budget()
        elif event.button.id == "generate-budgets":
            self._generate_budgets()
        elif event.button.id == "toggle-add-rule":
            self._show_rule_form()
        elif event.button.id == "edit-rule":
            self._edit_selected_rule()
        elif event.button.id == "delete-rule":
            self._delete_selected_rule()
        elif event.button.id == "save-rule":
            self._save_rule()
        elif event.button.id == "cancel-rule":
            self._hide_rule_form()

    def _selected_rule_id(self) -> int | None:
        table = self.query_one("#budget-rules-table", DataTable)
        if table.cursor_row is None or table.cursor_row >= len(self._rule_ids):
            return None
        return self._rule_ids[table.cursor_row]

    def _populate_rule_budget_options(self) -> None:
        budget_names = sorted({budget.name for budget in list_budgets(self.session_key)})
        self.query_one("#rule-budget", Select).set_options([(name, name) for name in budget_names])

    def _update_rule_toolbar_state(self) -> None:
        has_selection = self._selected_rule_id() is not None
        form_visible = self.query_one("#budget-rule-form", Vertical).display
        self.query_one("#edit-rule", Button).disabled = not has_selection or form_visible
        self.query_one("#delete-rule", Button).disabled = not has_selection or form_visible
        self.query_one("#toggle-add-rule", Button).disabled = form_visible

    def _update_save_rule_state(self) -> None:
        if not self.query_one("#budget-rule-form", Vertical).display:
            return
        match_type = self.query_one("#rule-match-type", Select).value
        match_value = self.query_one("#rule-match-value", Input).value.strip()
        budget = self.query_one("#rule-budget", Select).value
        is_valid = (
            not _select_is_empty(match_type)
            and bool(match_value)
            and not _select_is_empty(budget)
        )
        self.query_one("#save-rule", Button).disabled = not is_valid

    def _show_rule_form(self, *, editing_rule_id: int | None = None) -> None:
        self._editing_rule_id = editing_rule_id
        self._populate_rule_budget_options()
        form = self.query_one("#budget-rule-form", Vertical)
        form.display = True

        match_type = self.query_one("#rule-match-type", Select)
        match_value = self.query_one("#rule-match-value", Input)
        budget = self.query_one("#rule-budget", Select)

        if editing_rule_id is None:
            match_type.clear()
            match_value.value = ""
            budget.clear()
        else:
            rules = {rule.id: rule for rule in list_budget_mappings(self.session_key)}
            rule = rules.get(editing_rule_id)
            if rule is None:
                self.notify("Rule not found.", severity="error")
                self._hide_rule_form()
                self.refresh_data()
                return
            match_type.value = rule.match_type
            match_value.value = rule.match_value
            budget.value = rule.budget_name

        self._update_rule_toolbar_state()
        self._update_save_rule_state()
        match_value.focus()

    def _hide_rule_form(self) -> None:
        self._editing_rule_id = None
        form = self.query_one("#budget-rule-form", Vertical)
        form.display = False
        self.query_one("#rule-match-type", Select).clear()
        self.query_one("#rule-match-value", Input).value = ""
        self.query_one("#rule-budget", Select).clear()
        self.query_one("#save-rule", Button).disabled = True
        self._update_rule_toolbar_state()

    def _edit_selected_rule(self) -> None:
        rule_id = self._selected_rule_id()
        if rule_id is None:
            self.notify("Select a rule to edit.", severity="warning")
            return
        self._show_rule_form(editing_rule_id=rule_id)

    def _delete_selected_rule(self) -> None:
        rule_id = self._selected_rule_id()
        if rule_id is None:
            self.notify("Select a rule to delete.", severity="warning")
            return

        rules = {rule.id: rule for rule in list_budget_mappings(self.session_key)}
        rule = rules.get(rule_id)
        if rule is None:
            self.notify("Rule not found.", severity="error")
            self.refresh_data()
            return

        delete_budget_mapping(self.session_key, rule_id)
        type_label = _MATCH_TYPE_LABELS.get(rule.match_type, rule.match_type)
        self.notify(f"Deleted rule: {type_label} “{rule.match_value}” → {rule.budget_name}")
        self._hide_rule_form()
        self.refresh_data()

    def _save_rule(self) -> None:
        match_type = self.query_one("#rule-match-type", Select).value
        match_value = self.query_one("#rule-match-value", Input).value.strip()
        budget = self.query_one("#rule-budget", Select).value

        if _select_is_empty(match_type):
            self.notify("Choose a match type.", severity="warning")
            return
        if not match_value:
            self.notify("Match value is required.", severity="warning")
            return
        if _select_is_empty(budget):
            self.notify("Choose a budget category.", severity="warning")
            return

        try:
            if self._editing_rule_id is None:
                rule = create_budget_mapping(
                    self.session_key,
                    match_type=str(match_type),
                    match_value=match_value,
                    budget_name=str(budget),
                )
                action = "Created"
            else:
                rule = update_budget_mapping(
                    self.session_key,
                    self._editing_rule_id,
                    match_type=str(match_type),
                    match_value=match_value,
                    budget_name=str(budget),
                )
                action = "Updated"
        except ValueError as exc:
            self.notify(str(exc), severity="error")
            return

        type_label = _MATCH_TYPE_LABELS.get(rule.match_type, rule.match_type)
        self.notify(f"{action} rule: {type_label} “{rule.match_value}” → {rule.budget_name}")
        self._hide_rule_form()
        self.refresh_data()

    def _show_add_budget_form(self) -> None:
        form = self.query_one("#add-budget-form", Vertical)
        form.display = True
        self.query_one("#toggle-add-budget", Button).disabled = True
        self.query_one("#budget-name", Input).focus()

    def _hide_add_budget_form(self) -> None:
        form = self.query_one("#add-budget-form", Vertical)
        form.display = False
        self.query_one("#toggle-add-budget", Button).disabled = False
        self.query_one("#budget-name", Input).value = ""
        self.query_one("#budget-limit", Input).value = ""

    def _generate_budgets(self) -> None:
        existing = list_budgets(self.session_key)
        if existing:
            updated = regenerate_budgets(self.session_key)
            if not updated:
                self.notify("No spending data found to update budgets.", severity="warning")
                return
            self.notify(
                f"Updated {len(updated)} budgets from your spending history. "
                "Sync accounts first if mortgage payments look low."
            )
        else:
            created = generate_budgets(self.session_key)
            if not created:
                self.notify("No spending data found.", severity="warning")
                return
            names = ", ".join(b.name for b in created)
            self.notify(f"Created {len(created)} budgets: {names}")
        self.refresh_data()

    def _add_budget(self) -> None:
        name = self.query_one("#budget-name", Input).value.strip()
        limit_str = self.query_one("#budget-limit", Input).value.strip()
        if not name:
            self.notify("Category name is required.", severity="error")
            return
        try:
            limit_cents = int(round(float(limit_str) * 100))
        except ValueError:
            self.notify("Invalid limit amount.", severity="error")
            return

        create_budget(self.session_key, name, limit_cents)
        self.notify(f"Budget for {name} created.")
        self._hide_add_budget_form()
        self.refresh_data()

    def refresh_data(self) -> None:
        if not self.is_mounted:
            return

        summary = self.query_one("#budget-summary", Static)
        container = self.query_one("#budget-list", Vertical)
        container.remove_children()
        budgets = list_budgets(self.session_key)
        if not budgets:
            summary.update("")
            container.mount(Static("[status-warn]No budgets yet. Use Add Category or Generate from Spending.[/]"))
        else:
            total_limit = sum(budget.monthly_limit_cents for budget in budgets)
            total_spent = sum(budget.spent_cents for budget in budgets)
            total_remaining = sum(budget.remaining_cents for budget in budgets)
            overall_pct = (total_spent / total_limit * 100) if total_limit else 0.0
            summary.update(
                f"[stat-label]{len(budgets)} categories[/]  ·  "
                f"Budgeted {display_cents(total_limit, demo_mode=self.demo_mode)}/mo  ·  "
                f"Spent {display_cents(total_spent, demo_mode=self.demo_mode)}  ·  "
                f"Remaining {display_cents(total_remaining, demo_mode=self.demo_mode)}  ·  "
                f"{overall_pct:.0f}% used"
            )
            for budget in budgets:
                pct = budget.percent_used
                bar_class = "progress-fill"
                if pct >= 90:
                    bar_class += " danger"
                elif pct >= 75:
                    bar_class += " warning"

                bar_width = int(min(40, pct * 0.4))
                bar = "█" * bar_width
                remaining = display_cents(budget.remaining_cents, demo_mode=self.demo_mode)
                row = Static(
                    f"[bold]{budget.name}[/]  "
                    f"{display_cents(budget.spent_cents, demo_mode=self.demo_mode)} / "
                    f"{display_cents(budget.monthly_limit_cents, demo_mode=self.demo_mode)}  "
                    f"({pct:.0f}%)\n"
                    f"[{bar_class}]{bar}[/]  "
                    f"Remaining: {remaining}",
                    classes="budget-row",
                )
                container.mount(row)

        self._rule_ids = []
        table = self.query_one("#budget-rules-table", DataTable)
        table.clear(columns=True)
        table.add_columns("Match Type", "Match Value", "Budget")
        rules = list_budget_mappings(self.session_key)
        for rule in rules:
            type_label = _MATCH_TYPE_LABELS.get(rule.match_type, rule.match_type)
            self._rule_ids.append(rule.id)
            table.add_row(type_label, rule.match_value, rule.budget_name)

        if self.query_one("#budget-rule-form", Vertical).display:
            self._populate_rule_budget_options()

        self._update_rule_toolbar_state()