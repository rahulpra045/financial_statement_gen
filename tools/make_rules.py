#!/usr/bin/env python3
"""Writes fsgen/rules/schedule3.json: where each kind of Tally ledger goes (note lines), in plain data.
Edit this script (patterns are regular expressions on lower-case names) and run it to change the default rules."""
import json
from pathlib import Path

NOTES = [
    (3, "Share capital", ["n3.share_capital"]),
    (4, "Reserves and surplus", ["n4.reserves"]),
    (5, "Long-term borrowings", ["n5.secured_loans", "n5.unsecured_loans"]),
    (6, "Deferred tax asset / (liability), net", ["n6.deferred_tax"]),
    (7, "Short-term borrowings", ["n7.bank_overdraft", "n7.loans_directors", "n7.unsecured_loans"]),
    (8, "Trade payables", ["n8.trade_payables"]),
    (9, "Other current liabilities", ["n9.statutory_dues", "n9.employee_payables", "n9.expenses_payable",
                                       "n9.advances_customers", "n9.current_maturities", "n9.other_payables"]),
    (10, "Short-term provisions", ["n10.tax_provision", "n10.employee_provisions", "n10.other_provisions"]),
    (11, "Property, plant and equipment", ["n11.ppe"]),
    (12, "Inventories", ["n12.inventories"]),
    (13, "Trade receivables", ["n13.receivables"]),
    (14, "Cash and cash equivalents", ["n14.cash", "n14.bank"]),
    (15, "Other current assets", ["n15.gov_balances", "n15.advances_suppliers", "n15.prepaid", "n15.deposits",
                                   "n15.loans_advances", "n15.other"]),
]
PL_NOTES = {16: "Revenue from operations", 17: "Other income", 18: "Cost of materials consumed and direct expenses",
            19: "Employee benefits expense", 20: "Finance costs", 21: "Other expenses"}
# id: (note, label, side)   side: asset (debit +) | liability (credit +) | income | expense | memo
TARGETS = {
    "n3.share_capital": (3, "Equity share capital", "liability"),
    "n4.reserves": (4, "Reserves and surplus (as per books)", "liability"),
    "n5.secured_loans": (5, "Term loans from banks / financial institutions (secured)", "liability"),
    "n5.unsecured_loans": (5, "Other long-term loans (unsecured)", "liability"),
    "n6.deferred_tax": (6, "Deferred tax asset / (liability), net", "asset"),
    "n7.bank_overdraft": (7, "Bank overdraft / cash credit", "liability"),
    "n7.loans_directors": (7, "Loans from directors and related parties", "liability"),
    "n7.unsecured_loans": (7, "Unsecured loans repayable on demand", "liability"),
    "n8.trade_payables": (8, "Trade payables", "liability"),
    "n9.statutory_dues": (9, "Statutory dues payable (GST, TDS and others)", "liability"),
    "n9.employee_payables": (9, "Salary, wages and remuneration payable", "liability"),
    "n9.expenses_payable": (9, "Expenses payable", "liability"),
    "n9.advances_customers": (9, "Advances from customers", "liability"),
    "n9.current_maturities": (9, "Current maturities of long-term borrowings", "liability"),
    "n9.other_payables": (9, "Other payables", "liability"),
    "n10.tax_provision": (10, "Provision for income tax", "liability"),
    "n10.employee_provisions": (10, "Provision for employee benefits", "liability"),
    "n10.other_provisions": (10, "Other provisions", "liability"),
    "n11.ppe": (11, "Property, plant and equipment (net block as per books)", "asset"),
    "n12.inventories": (12, "Inventories (stock-in-hand)", "asset"),
    "n13.receivables": (13, "Trade receivables", "asset"),
    "n14.cash": (14, "Cash in hand", "asset"),
    "n14.bank": (14, "Balances with banks", "asset"),
    "n15.gov_balances": (15, "Balances with government authorities (GST input, TDS, advance tax)", "asset"),
    "n15.advances_suppliers": (15, "Advances to suppliers", "asset"),
    "n15.prepaid": (15, "Prepaid expenses", "asset"),
    "n15.deposits": (15, "Security deposits", "asset"),
    "n15.loans_advances": (15, "Loans and advances", "asset"),
    "n15.other": (15, "Other current assets", "asset"),
    "n16.revenue": (16, "Revenue from operations", "income"),
    "n17.other_income": (17, "Other income", "income"),
    "n18.materials": (18, "Purchases of materials", "expense"),
    "n18.direct": (18, "Direct expenses", "expense"),
    "n18.inventory_change": (18, "Opening / closing stock adjustments", "expense"),
    "n19.employee": (19, "Employee benefits expense", "expense"),
    "n20.finance": (20, "Finance costs", "expense"),
    "n21.other_exp": (21, "Other expenses", "expense"),
    "pl.depreciation": (None, "Depreciation", "expense"),
    "pl.tax": (None, "Income tax expense booked as an expense", "expense"),
    "net.gst": (None, "GST (input credit set off against output)", "net"),
    "memo.pl_account": (None, "Profit & Loss A/c line (the result Tally shows; not a balance sheet item)", "memo"),
    "x.ignore": (None, "Ignore (not part of the statements)", "memo"),
}

NETS = {"net.gst": {"liability": "n9.statutory_dues", "asset": "n15.gov_balances"}}  # where a netted total lands


def R(debit=None, credit=None, target=None, **match):
    d = {"match": match}
    d["debit"], d["credit"] = (target, target) if target else (debit, credit)
    return d

# First matching rule wins, so specific rules come before general ones.
RULES = [
    # the result line Tally prints in the trial balance
    R(target="memo.pl_account", name=r"^profit\s*(&|and)\s*loss"),
    # deferred tax
    R(target="n6.deferred_tax", name=r"deferred tax|deffered tax|^dta$|^dtl$"),
    # GST ledgers are set off against each other and shown net (payable, or receivable if input exceeds output)
    R(target="net.gst", top=r"current liabilities|current assets",
      name=r"\bgst\b|cgst|sgst|igst|\binput\b|\boutput\b|\bitc\b"),
    # capital
    R(target="n4.reserves", top=r"capital account", name=r"reserve|surplus|retained|profit|p\s*&\s*l"),
    R(target="n4.reserves", group=r"reserves?\s*(&|and)\s*surplus"),
    R(target="n3.share_capital", top=r"capital account"),
    # loans
    R(debit="n14.bank", credit="n7.bank_overdraft", group=r"bank od|overdraft|cash credit"),
    R(target="n5.secured_loans", group=r"^secured loans?$"),
    R(debit="n15.loans_advances", credit="n7.loans_directors", top=r"loans \(liability\)", name=r"director|promoter"),
    R(debit="n15.loans_advances", credit="n7.unsecured_loans", group=r"^unsecured loans?$"),
    R(debit="n15.loans_advances", credit="n5.secured_loans", top=r"loans \(liability\)"),
    # current liabilities
    R(debit="n15.gov_balances", credit="n9.statutory_dues", group=r"^duties\s*(&|and)\s*taxes$"),
    R(debit="n15.advances_suppliers", credit="n8.trade_payables", group=r"^sundry creditors$"),
    R(debit="n15.other", credit="n10.tax_provision", name=r"provision.*tax|tax provision", top=r"current liabilities|provisions"),
    R(debit="n15.other", credit="n10.employee_provisions", name=r"provision.*(gratuity|bonus|leave|employee|salary)",
      top=r"current liabilities|provisions"),
    R(debit="n15.other", credit="n10.other_provisions", group=r"^provisions?$"),
    R(debit="n15.other", credit="n10.other_provisions", name=r"^provision", top=r"current liabilities"),
    R(debit="n15.other", credit="n9.employee_payables", group=r"salary|wages?|remuneration|employee", top=r"current liabilities"),
    R(debit="n15.other", credit="n9.advances_customers", name=r"advance (received|from)|customer advance|advance against",
      top=r"current liabilities"),
    R(debit="n15.other", credit="n9.current_maturities", name=r"current maturit", top=r"current liabilities"),
    R(debit="n15.other", credit="n9.employee_payables", name=r"salary|wages?|remuneration|bonus|\bpf\b|\besi\b|staff|employee|director",
      top=r"current liabilities"),
    R(debit="n15.other", credit="n9.expenses_payable",
      name=r"payable|outstanding|audit|accounting|professional|legal|rent|electricity|telephone|expenses", top=r"current liabilities"),
    R(debit="n15.other", credit="n9.other_payables", top=r"current liabilities"),
    # fixed assets
    R(target="n11.ppe", top=r"fixed assets"),
    # current assets
    R(debit="n13.receivables", credit="n9.advances_customers", group=r"^sundry debtors$"),
    R(target="n12.inventories", group=r"^stock[- ]in[- ]hand$"),
    R(target="n14.cash", group=r"^cash[- ]in[- ]hand$"),
    R(debit="n14.bank", credit="n7.bank_overdraft", group=r"^bank accounts?$"),
    R(target="n15.deposits", group=r"^deposits? \(asset\)$"),
    R(target="n15.deposits", group=r"loans\s*(&|and)\s*advances \(asset\)", name=r"security|deposit"),
    R(target="n15.loans_advances", group=r"loans\s*(&|and)\s*advances \(asset\)"),
    R(debit="n15.gov_balances", credit="n9.statutory_dues", top=r"current assets",
      name=r"\btds\b|\btcs\b|advance tax|income tax|\bgst\b|cgst|sgst|igst|\binput\b|\bitc\b"),
    R(target="n15.prepaid", top=r"current assets", name=r"prepaid"),
    R(target="n15.advances_suppliers", top=r"current assets", name=r"advance"),
    R(debit="n15.other", credit="n9.other_payables", top=r"current assets"),
    R(target="n15.other", top=r"misc\.? expenses"),
    # income
    R(target="n16.revenue", top=r"revenue accounts", name=r"^sales?\b|work done|contract receipt"),
    R(target="n18.materials", top=r"revenue accounts", name=r"^purchases?\b"),
    R(target="n16.revenue", group=r"^sales accounts$|income \(direct|^direct incomes?$"),
    R(target="n17.other_income", group=r"^indirect incomes?$|income \(indirect"),
    # expenses
    R(target="n18.inventory_change", name=r"^(opening|closing) stock"),
    R(target="n18.materials", group=r"^purchase accounts$"),
    R(target="n18.direct", group=r"^direct expenses$|expenses \(direct"),
    R(target="pl.depreciation", group=r"indirect expenses|expenses \(indirect", name=r"depreciation"),
    R(target="n20.finance", group=r"indirect expenses|expenses \(indirect",
      name=r"^interest(?!.*(tds|tax|gst|late|delay))|loan processing|finance charge"),
    R(target="n19.employee", group=r"indirect expenses|expenses \(indirect",
      name=r"salary|wages?|remuneration|bonus|staff welfare|\bpf\b|\besi\b|gratuity|employee|director"),
    R(target="n21.other_exp", group=r"indirect expenses|expenses \(indirect"),
]

def main():
    out = {
        "notes": [{"no": n, "title": t, "lines": l} for n, t, l in NOTES],
        "pl_notes": [{"no": n, "title": t} for n, t in PL_NOTES.items()],
        "targets": {k: dict({"note": v[0], "label": v[1], "side": v[2]}, **NETS.get(k, {})) for k, v in TARGETS.items()},
        "rules": RULES,
    }
    for r in RULES:  # every rule must point at real targets
        for k in ("debit", "credit"):
            assert r[k] in TARGETS, r
    p = Path(__file__).resolve().parent.parent / "fsgen" / "rules" / "schedule3.json"
    p.write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Wrote {p} ({len(RULES)} rules, {len(TARGETS)} targets)")

if __name__ == "__main__":
    main()
