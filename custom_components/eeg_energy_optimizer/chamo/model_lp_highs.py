import numpy as np
import highspy

def opt(steps, c, data, p2e, battery_end_target):
	"""
	This optimizes the model by:
	maximize((grid_pos * feedin_price).sum() - (grid_neg * consumption_price).sum()
		- battery_p_max_var * c.max_battery_cost - grid_p_pos_max_var * c.max_gridexport_cost
		- battery_pos.sum() * c.battery_cost - battery_high2.sum() * c.battery_cost
		- grid_excess_import * c.max_gridimport_cost)
	"""

	# Unpack parameter data for convenience and early reporting of missing data:
	consumption = data['consumption']
	dc_production = data['dc_production']
	feedin_limit = data['feedin_limit']
	bor = data['bor']
	feedin_price = data['feedin_price']
	consumption_price = data['consumption_price']

	battery_delta_limit = tuple(p2e * c.battery_power_limit)

	battery_free_ub = c.battery_capacity - bor
	# We might start with a negativ battery_free value. That's the case
	# when we come out of cell balancing and the battery is above the
	# usual limit.
	# battery_free_lb is calculated to not force discharging to the grid,
	# but be fairly tight otherwise.
	# The alternative would be a penaltiy for overfull batteries. But that
	# seems like an inferior approach.
	battery_free_lb = ((consumption - dc_production).clip(min=0).cumsum() + c.battery_free).clip(max=0)
	# This migth make the system unsolveable if there are only few time steps
	# and a low c.battery_power_limit and the battery is fairly full...
	# But few time steps seem like a broken use case anyway, so we don't mind crashing.
	battery_free_lb[-1] = c.battery_capacity - battery_end_target

	model = highspy.highs.Highs()
	model.setOptionValue('output_flag', False)

	battery_free = model.addVariables(steps, lb = tuple(battery_free_lb), ub = tuple(battery_free_ub))

	battery_pos = model.addVariables(steps, lb = 0, ub = battery_delta_limit, obj = -c.battery_cost)
	battery_neg = model.addVariables(steps, lb = 0, ub = battery_delta_limit)
	grid_pos = model.addVariables(steps, lb = 0, ub = tuple(np.minimum(feedin_limit, c.ac_limit * p2e - consumption)), obj = tuple(feedin_price))
	grid_neg = model.addVariables(steps, lb = 0, obj = tuple(-consumption_price))
	pv_to_ac = model.addVariables(steps, lb = 0)

	# Since we can't do proper internal resistance in a linear model,
	# we assume that (dis)charging below 0.1C is free and above we have
	# (linear) losses with one step. These variables define the loss part:
	battery_high1 = model.addVariables(steps, lb = 0, ub = tuple(p2e * c.battery_capacity / 10))
	# The upper bound is important to prevent unphysical results.
	# See comment at the constraint below.
	battery_high2 = model.addVariables(steps, lb = 0, ub = tuple((p2e * (c.battery_power_limit - c.battery_capacity / 5)).clip(min = 0)), obj = -c.battery_cost)

	battery_p_max_var = model.addVariable(lb = 0, obj = -c.max_battery_cost)
	grid_p_pos_max_var = model.addVariable(lb = 0, obj = -c.max_gridexport_cost)
	grid_excess_import = model.addVariable(lb = 0, obj = -c.max_gridimport_cost)

	model.addConstrs(p2e * battery_p_max_var - battery_neg - battery_pos >= 0)
	# This constraint for battery losses is not completely correct:
	# When consumption prices are (deeply) negative, the solver might increase
	# battery_pos and battery_neg and artificially maximize battery losses.
	# However, it shouldn't be too bad so long as battery_high2 is bounded reasonably.
	battery_no_loss = battery_pos + battery_neg - battery_high1 - battery_high2
	model.addConstrs(0 <= battery_no_loss)
	model.addConstrs(battery_no_loss <= p2e * c.battery_capacity / 10)

	model.addConstrs(p2e * grid_p_pos_max_var - grid_pos >= 0)
	model.addConstrs(p2e * grid_excess_import >= grid_neg - p2e * c.free_gridimport_limit)

	# --- LOCAL CHANGE: Heizstab als bewertete Senke (see README.md 1) ---
	#
	# Ohne ihn ist 'discard' wertlos: Das Modell regelt ab, wenn es muss,
	# und der Heizstab bekommt den Rest geschenkt. Mit Wärmewert wird daraus
	# eine echte Alternative — und damit rechnet sich eine Abendentladung
	# nur noch, wenn die Einspeisung mehr bringt als die Wärme, die morgen
	# aus derselben Kilowattstunde würde.
	#
	# Drei Bedingungen müssen zusammenkommen, sonst wird nichts gebaut und
	# das Modell bleibt Zeile für Zeile das von vorher: eine Leistung, ein
	# Wärmewert und ein Aufnahmebudget des Puffers. Fehlt eines, ist der
	# Weg nicht bewertbar — und ein unbegrenzt bewerteter Heizstab würde
	# jede Entladung dauerhaft blockieren.
	heizstab_max_kw = float(getattr(c, 'heizstab_max_kw', 0.0) or 0.0)
	heizstab_waermewert = float(getattr(c, 'heizstab_waermewert', 0.0) or 0.0)
	heizstab_budget_kwh = float(getattr(c, 'heizstab_budget_kwh', 0.0) or 0.0)
	heizstab_aktiv = (
		heizstab_max_kw > 0 and heizstab_waermewert > 0 and heizstab_budget_kwh > 0
	)
	if heizstab_aktiv:
		# Der Heizstab hängt auf der AC-Seite, die Schranke unten ist DC —
		# deshalb die Obergrenze in DC umrechnen. Wärme NUR aus echtem
		# Überschuss: was die PV über den Hausverbrauch hinaus liefert. Ohne
		# diese Schranke deckt das Modell den Hausverbrauch aus der Batterie
		# und schickt dafür die PV in den Puffer — netto wandert gespeicherte
		# Energie in die Wärme. Formal ist das kein Batteriestrom im
		# Heizstab, wirtschaftlich schon, und es ist eine schlechte Wette:
		# Der Gewinn ist der Wärmewert über der Einspeisevergütung (Grünbach,
		# 14.09.2026: +3,19 ct/kWh), der Verlust bei zu hoher PV-Prognose der
		# Bezugspreis abzüglich Wärmewert (−8,13 ct/kWh) — die Energie muss
		# abends zurückgekauft werden. Das entscheidet ein Betreiber nicht je
		# Tag neu, deshalb eine harte Schranke und keine Frage der Bewertung.
		ueberschuss_dc = (dc_production - consumption / c.ac_efficiency).clip(min = 0)
		heater_ub = np.minimum(np.minimum(dc_production, p2e * heizstab_max_kw / c.ac_efficiency), ueberschuss_dc)
		# Wärme zum vereinbarten Wert, AC-seitig bewertet.
		heater = model.addVariables(steps, lb = 0, ub = tuple(heater_ub), obj = heizstab_waermewert * c.ac_efficiency)
		# Je Tag nicht mehr, als der Puffer noch aufnimmt. Bewusst JE TAG und
		# nicht über den ganzen Horizont: Der Puffer ist kein Vorrat, der
		# einmal gefüllt wird — über Nacht kühlt er aus und wird leergezapft,
		# am nächsten Tag ist also wieder Platz. Mit einer einzigen Schranke
		# über 48 Stunden sparte das Modell die Kapazität für den sonnigsten
		# Tag auf und ließ die Wärme heute liegen, obwohl sie bis dahin
		# ohnehin verloren geht (Grünbach, 13.09.2026: 18,4 kWh geplant, davon
		# 0 für heute und alles für übermorgen). Für jeden Tag dieselbe
		# Schranke: Sie kommt aus der gemessenen Puffertemperatur und gilt
		# damit exakt für heute; für die Folgetage ist sie eine Annahme, die
		# jeder Planlauf korrigiert.
		tage = data['day']
		for tag in np.unique(tage):
			model.addConstr(sum(heater[i] for i in np.flatnonzero(tage == tag)) * c.ac_efficiency <= heizstab_budget_kwh)
	else:
		heater = 0

	# LOCAL CHANGE (see README.md 5): grid charging only where the config
	# allows it, bounded per slot (AC energy). Without the bound the model
	# is the one with c.no_grid_charging.
	ac_to_battery_ub = data.get('ac_to_battery_ub')
	if c.no_grid_charging and ac_to_battery_ub is None:
		ac_to_battery = 0
		dc_constr = model.addConstrs(pv_to_ac + (1 / c.dcdc_efficiency) * battery_neg + heater <= dc_production)
	else:
		ub = tuple(ac_to_battery_ub) if ac_to_battery_ub is not None else highspy.kHighsInf
		ac_to_battery = model.addVariables(steps, lb = 0, ub = ub)
		dc_constr = model.addConstrs(pv_to_ac + (1 / c.dcdc_efficiency) * battery_neg + heater - (c.acdc_efficiency / c.dcdc_efficiency) * ac_to_battery <= dc_production)
		if ac_to_battery_ub is not None:
			# LOCAL CHANGE (see README.md 5a): outside the allowed slots the
			# battery (and the heater beside it) takes only the surplus. PV
			# into the battery while the house buys from the grid is grid
			# charging too - 5 % cheaper than ac_to_battery, because the PV
			# skips both conversions - and the model took it in any slot
			# with a little sun, bypassing the allowed slots and their
			# minimum advantage. The inverter's automatic mode cannot do it
			# either: it feeds the house first.
			surplus_dc = np.clip(dc_production - consumption / c.ac_efficiency, 0, None)
			for i in np.flatnonzero(np.asarray(ac_to_battery_ub) <= 0):
				model.addConstr((1 / c.dcdc_efficiency) * battery_neg[i] + (heater[i] if heizstab_aktiv else 0) <= surplus_dc[i])

	ac_constr = model.addConstrs(pv_to_ac * c.ac_efficiency + c.ac_efficiency * battery_pos +
		 grid_neg - ac_to_battery - consumption - grid_pos
		 - c.battery_resistance * battery_high1 - 2 * c.battery_resistance * battery_high2 == 0)

	battery_free_shift = np.roll(battery_free, 1)
	battery_free_shift[0] = c.battery_free
	battery_constr = model.addConstrs(battery_pos - battery_neg - battery_free + battery_free_shift == 0)

	model.maximize()
	status = model.getModelStatus()
	if status != highspy.HighsModelStatus.kOptimal:
		raise RuntimeError('Solver failed with status: ' + model.modelStatusToString(status))

	battery_neg_result = model.vals(battery_neg)
	discard = dc_production - model.vals(pv_to_ac) - (1 / c.dcdc_efficiency) * battery_neg_result
	# LOCAL CHANGE (see README.md 5): with a grid charging bound too.
	if not (c.no_grid_charging and ac_to_battery_ub is None):
		discard += (c.acdc_efficiency / c.dcdc_efficiency) * model.vals(ac_to_battery)

	return {'grid' : model.vals(grid_pos) - model.vals(grid_neg),
		'battery_delta' : model.vals(battery_pos) - battery_neg_result,
		'battery' : model.vals(battery_free),
		'battery_ub' : battery_free_ub.clip(min = c.battery_capacity - c.max_blackout_reserve),
		'discard' : discard,
		# LOCAL CHANGE (see README.md 1): part of 'discard'.
		'heater' : model.vals(heater) if heizstab_aktiv else np.zeros(steps),
		'ac_price' : -model.constrDuals(ac_constr),
		'bat_price' : model.constrDuals(battery_constr),
		'dc_price' : model.constrDuals(dc_constr)}
