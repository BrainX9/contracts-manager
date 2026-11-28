"""
Laufzeit, Verlängerung und Kündigungsfrist eines Vertrags (Version 0.13.0,
Issue #22). Ohne zusätzliche Abhängigkeit: Monate werden selbst gerechnet,
ein Tag, den es im Zielmonat nicht gibt, wird zum Monatsende (31.01. + 1
Monat = 28.02. bzw. 29.02.).

- Ende der Laufzeit = Vertragsbeginn + Laufzeit; ist es vorbei und eine
  Verlängerung angegeben, wird so oft verlängert, bis die Kündigungsfrist
  noch nicht abgelaufen ist.
- Kündigen bis = Ende der Laufzeit − Kündigungsfrist.

Das Laufzeitende wird nie gespeichert, sondern immer berechnet.
"""

import calendar
from dataclasses import dataclass
from datetime import date, timedelta

# Einheit -> (Tage, Monate)
UNITS = {
    "days": (1, 0),
    "weeks": (7, 0),
    "months": (0, 1),
    "quarters": (0, 3),
    "years": (0, 12),
}

# Schutz gegen Endlosschleifen bei sehr kurzen Verlängerungen
MAX_RENEWALS = 10000


def add_months(value, months):
    month_index = value.month - 1 + months
    year = value.year + month_index // 12
    month = month_index % 12 + 1
    day = min(value.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def shift(value, amount, unit, sign=1):
    """``value`` um ``amount`` Einheiten verschieben (``sign`` -1 = zurück)."""
    days, months = UNITS[unit]
    if months:
        return add_months(value, sign * amount * months)
    return value + timedelta(days=sign * amount * days)


@dataclass(frozen=True)
class Term:
    start: date        # Beginn der laufenden Periode
    end: date          # letzter Tag der laufenden Periode
    notice_by: date    # letzter Tag für die Kündigung
    renewals: int      # wie oft schon verlängert


def _periods(contract):
    """
    Perioden (Beginn, Ende) ab Vertragsbeginn: zuerst die Laufzeit, danach
    die Verlängerungen. Ende = Beginn + Dauer − 1 Tag (ab 01.07. für 2 Jahre
    läuft bis 30.06.).
    """
    period_start = contract.start_date
    amount, unit = contract.term_value, contract.term_unit
    renew = bool(contract.renewal_value and contract.renewal_unit)
    for number in range(MAX_RENEWALS + 1):
        end = shift(period_start, amount, unit) - timedelta(days=1)
        yield number, period_start, end
        if not renew:
            return
        period_start = end + timedelta(days=1)
        amount, unit = contract.renewal_value, contract.renewal_unit


def has_term(contract):
    return bool(contract.start_date and contract.term_value and contract.term_unit)


def current_term(contract, today):
    """
    Periode, deren Kündigungsdatum noch nicht vorbei ist (ab ``today``),
    oder None, wenn Angaben fehlen (Beginn, Laufzeit, Kündigungsfrist) oder
    die Frist ohne Verlängerung schon abgelaufen ist.
    """
    if not (has_term(contract) and contract.notice_value is not None and contract.notice_unit):
        return None
    for number, period_start, end in _periods(contract):
        notice_by = shift(end, contract.notice_value, contract.notice_unit, sign=-1)
        if notice_by >= today:
            return Term(start=period_start, end=end, notice_by=notice_by, renewals=number)
    return None


def term_end(contract, today):
    """
    Ende der laufenden Periode für die Anzeige (ohne Kündigungsfrist): die
    erste Periode, die heute noch läuft, sonst das letzte bekannte Ende.
    None ohne Beginn oder Laufzeit.
    """
    if not has_term(contract):
        return None
    end = None
    for _number, _start, end in _periods(contract):
        if end >= today:
            break
    return end
