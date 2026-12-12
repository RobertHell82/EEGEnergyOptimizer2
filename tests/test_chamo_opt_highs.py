"""Tests für Haralds opt() auf HiGHS (``chamo/opt.py`` + ``model_lp_highs.py``).

Bis 2.1.96 lief ``opt()`` als Haralds optlang-Fassung über einen eigenen
optlang-kompatiblen Adapter auf HiGHS (``highs_adapter.py``), und dieser Test
verglich ihn Spalte für Spalte mit GLPK. Seit 2.1.97 ist ``opt_highs.py``
Haralds eigene HiGHS-Fassung (highspy direkt), der Adapter ist weg; seit
2.1.101 in seiner Drei-Dateien-Struktur (opt.py, blackoutreserve.py,
model_lp_highs.py). Dass der
Wechsel nichts verändert, ist einmalig über den ganzen Replay-Korpus belegt
(``chamo/README.md``, „Basis seit 2.1.97“); laufend prüfen das die
Modelltests (``test_modell_nachweis``, ``test_replay_korpus``, …).

Hier bleibt, was nur an der Solver-Anbindung hängt: ein energetisch
konsistenter Fahrplan, ein lauter Fehler bei einem unlösbaren Modell und
kein Solver-Protokoll auf stdout.

Die chamo-Module werden absichtlich flach über den Ordnerpfad geladen, nicht
über das Integrations-Package: so hängt der Test nicht an den
Home-Assistant-Stubs.
"""

import pathlib
import sys

import pytest

pd = pytest.importorskip("pandas")
np = pytest.importorskip("numpy")
pytest.importorskip("highspy")

CHAMO_DIR = (
    pathlib.Path(__file__).resolve().parents[1]
    / "custom_components"
    / "eeg_energy_optimizer"
    / "chamo"
)
if str(CHAMO_DIR) not in sys.path:
    sys.path.insert(0, str(CHAMO_DIR))

import config_dummy  # noqa: E402
import opt as chamo_opt  # noqa: E402

TZ = "Europe/Vienna"
START = pd.Timestamp("2026-08-24 05:00", tz=TZ)
SLOTS = 36 * 4  # 36 Stunden im 15-Minuten-Raster
TIME_RES = 900
P2E = TIME_RES / 3600


def _index() -> pd.DatetimeIndex:
    return pd.date_range(START, periods=SLOTS, freq="15min")


def _pv() -> pd.Series:
    """PV-Tagesgang: Sinus-Halbwelle 06:00–20:00, Spitze 8 kW."""
    index = _index()
    hours = index.hour + index.minute / 60
    return pd.Series(8.0 * np.clip(np.sin((hours - 6) / 14 * np.pi), 0, None) ** 1.3, index=index)


def _load() -> pd.Series:
    """Hausverbrauch: 0,3 kW Grundlast plus Morgen- und Abendspitze."""
    index = _index()
    hours = index.hour + index.minute / 60
    morning = 1.4 * np.exp(-(((hours - 7.5) / 1.2) ** 2))
    evening = 2.2 * np.exp(-(((hours - 19.0) / 1.6) ** 2))
    return pd.Series(0.3 + morning + evening, index=index)


class _Forecast:
    def __init__(self) -> None:
        self._pv = _pv()

    def production(self, start_time):
        return self._pv.loc[start_time:]

    def min_production(self, start_time):
        # Worst Case: 60 % des Erwartungswerts, entspricht grob Solcast p10
        return self.production(start_time) * 0.6


class _Config(config_dummy.Config):
    """Synthetische Anlage: 12,5 kWh Speicher, 8 kWp, 10 kW Wechselrichter."""

    battery_capacity = 12.5
    battery_free = 8.0
    battery_power_limit = 5.0
    ac_limit = 10.0
    max_blackout_reserve = 0.0  # Blackout-Vorsorge aus

    def __init__(self) -> None:
        super().__init__(time_res=TIME_RES)
        self.forecast = _Forecast()
        self._consumption = _load()

    def consumption(self, start_time):
        return self._consumption.loc[start_time:]


# ---------------------------------------------------------------------------
# opt() auf HiGHS
# ---------------------------------------------------------------------------


def test_fahrplan_ist_energetisch_konsistent():
    """Der Batterieverlauf muss zur geplanten Batterieleistung passen."""
    config = _Config()
    table = chamo_opt.opt(config, START)

    assert len(table) == SLOTS
    assert not table[["grid_p", "battery_p", "battery"]].isna().to_numpy().any()

    # battery = freie Kapazität; sie wächst genau um die entladene Energie
    erwartet = config.battery_free + (table.battery_p * P2E).cumsum()
    assert np.allclose(table.battery.astype(float), erwartet, atol=1e-6)

    # Grenzen der Batterie eingehalten
    assert (table.battery.astype(float) <= table.battery_ub.astype(float) + 1e-6).all()
    assert (table.battery.astype(float) <= config.battery_capacity + 1e-6).all()
    assert (table.battery_p.abs() <= config.battery_power_limit + 1e-6).all()

    # Kein Netzbezug zum Laden, solange no_grid_charging gilt
    assert config.no_grid_charging
    assert (table.grid_p.astype(float) >= -1e-6).all()


def test_unloesbares_modell_meldet_den_solver_status(monkeypatch):
    """Ohne optimale Lösung ein lauter Fehler mit dem Status.

    Die Prüfung ist Haralds (655fa48, früher unser § 6): ohne sie liest
    highspy nach einem unlösbaren Modell still lauter Nullen aus.
    ``__init__.py`` liest das Wort nach „Solver failed with status:“ für die
    Telemetrie aus — der Wortlaut ist deshalb Teil des Vertrags.
    """
    import highspy

    monkeypatch.setattr(
        highspy.Highs, "getModelStatus",
        lambda self: highspy.HighsModelStatus.kInfeasible)
    with pytest.raises(RuntimeError, match=r"Solver failed with status: Infeasible"):
        chamo_opt.opt(_Config(), START)


def test_kein_solver_protokoll(capfd):
    """HiGHS druckt sein Protokoll sonst bei jedem Lauf — jede Minute ins HA-Log."""
    chamo_opt.opt(_Config(), START)
    out, err = capfd.readouterr()
    assert "HiGHS" not in out + err
