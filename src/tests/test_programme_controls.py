"""Bounded malformed native calendar controls; genuine two-source oracle in EV531."""
import pytest
from src.application.services.programme_controls import _xer_calendar


def source(extra='', exception=''):
    days=''.join(f'(0||{i}()())' for i in range(1,8))
    return f'(0||CalendarData()((0||DaysOfWeek()({days}))(0||VIEW(ShowTotal|Y)())(0||Exceptions()({exception})){extra}))'


def test_raw_calendar_day_scope_and_unmapped_exception():
    v=_xer_calendar(source(exception='(0||0(d|40544)((0||0(s|08:00|f|16:00)())))'))
    assert len(v)==8 and v[-1]==('Exceptions','0','d|40544',[['08:00','16:00']])
    assert all(x[0]=='DaysOfWeek' and x[3]==[] for x in v[:7])


@pytest.mark.parametrize('bad',[source(extra='(0||Unknown()())'),source(exception='(0||0(d|unknown)())'),source().replace('(0||7()())','(0||6()())'),source()+'extra'])
def test_unqualified_calendar_source_never_silently_truncated(bad):
    with pytest.raises(ValueError):_xer_calendar(bad)
