from datetime import date

from swc import classify_release

TODAY = date(2026, 6, 6)


def test_date_full_future_is_concrete():
    assert classify_release('date_full', date(2026, 8, 3), TODAY) == ('concrete', date(2026, 8, 3))


def test_date_full_past_is_released():
    assert classify_release('date_full', date(2026, 6, 5), TODAY) == ('released', date(2026, 6, 5))


def test_empty_display_with_past_ts_is_released():
    # Released games come back with cs=None, display='' and a real timestamp.
    assert classify_release('', date(2026, 5, 5), TODAY) == ('released', date(2026, 5, 5))


def test_date_year_is_estimated():
    assert classify_release('date_year', date(2026, 12, 31), TODAY) == ('estimated', date(2026, 12, 31))


def test_date_quarter_is_estimated():
    assert classify_release('date_quarter', date(2027, 6, 30), TODAY) == ('estimated', date(2027, 6, 30))


def test_date_month_is_estimated():
    assert classify_release('date_month', date(2026, 11, 30), TODAY) == ('estimated', date(2026, 11, 30))


def test_text_tba_is_unannounced():
    assert classify_release('text_tba', None, TODAY) == ('unannounced', None)


def test_text_comingsoon_is_unannounced():
    assert classify_release('text_comingsoon', None, TODAY) == ('unannounced', None)


def test_empty_without_ts_is_unannounced():
    assert classify_release('', None, TODAY) == ('unannounced', None)


def test_date_full_without_ts_is_unannounced():
    assert classify_release('date_full', None, TODAY) == ('unannounced', None)


def test_date_year_without_ts_is_unannounced():
    assert classify_release('date_year', None, TODAY) == ('unannounced', None)


def test_date_full_today_is_concrete():
    # Boundary: today is not "past", so it classifies as concrete (not released).
    assert classify_release('date_full', TODAY, TODAY) == ('concrete', TODAY)


def test_unknown_token_with_ts_falls_back_to_dated():
    # An unknown, non-date_/text_ token with a real timestamp is treated as a real date.
    assert classify_release('something_new', date(2027, 1, 1), TODAY) == ('concrete', date(2027, 1, 1))
