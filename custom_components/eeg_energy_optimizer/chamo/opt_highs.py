import pandas as pd
try:
	from .highs_adapter import Constraint, Model, Objective, Variable
except ImportError:  # Skriptbetrieb ohne Package-Kontext
	from highs_adapter import Constraint, Model, Objective, Variable

log_performance = False

def extract_values(series):
	def value(x):
		try:
			return x.primal
		except AttributeError:
			return x
	return series.map(value)

def opt(c, start_time):
	"""
	Build a model (using optlang) and solve it.

	Parameters:
	c : Instance of a subclass of config_dummy.Config
	start_time : Timestamp when c.battery_free is valid. (i.e. nowish)

	Return value: optimized timetable as pandas DataFrame with columns:
	'grid_p' : power to/from the grid in kW - positive values: export
	'PV' : DC power available from the PV modules - forecast in kW
	'consumption' : local consumption forecast in kW as positive values
	'battery_p' : DC power to/from the battery in kW - positive values: discharging
	'battery' : Energy [kWh] the battery can take until it is full.
		    Negative values (over full) is possible, if target SoC < 100%.
	'battery_ub' : upper limit for 'battery' as per dynamic blackout reserve
	'discard' : DC power [kW], that has to be discarded.
	'heater' : DC power [kW] out of 'discard' that goes into the heating rod
		   (0 unless heating rod power, heat value and buffer budget are set).
	'ac_price' : value of AC power [Currency/kWh]
	'bat_price' : value of energy in battery [Currency/kWh]
	'dc_price' : value of DC power [Currency/kWh]
	'feedin_price' : What we get for exporting to the grid. [Currency/kWh]
	'consumption_price' : What we pay for buying from the grid. [Currency/kWh]
	"""

	if log_performance: print('Begin:', start_time.now())
	p2e = c.time_res / 3600
	parameters = pd.DataFrame({
		'consumption' : c.consumption(start_time),
		'dc_production' : c.forecast.production(start_time),
		'min_production' : c.forecast.min_production(start_time),
		'consumption_price' : c.consumption_price(start_time) * c.time_res / 3600,
		'feedin_price' : c.feedin_price(start_time) * c.time_res / 3600,
		'feedin_limit' : c.feedin_limit(start_time)}
	).resample(pd.Timedelta(seconds=c.time_res)).interpolate(limit_direction='backward')
	parameters.dropna(inplace=True)
	parameters['i'] = '_' + pd.RangeIndex(stop=len(parameters)).astype(str)

	# Calculate dynamic blackout reserve
	# This is also used to guarantee early filling of battery when the weather is unstable.
	residual = (parameters.consumption - parameters.min_production) * p2e
	bor_limit = pd.Series(c.battery_capacity, index=parameters.index).mask(residual > 0, c.max_blackout_reserve)
	bor = residual.rolling(c.blackout_time).apply(lambda x: x.cumsum().max())
	bor = bor.shift(-1, c.blackout_time).reindex_like(parameters).fillna(0).clip(upper=bor_limit, lower=0)

	# Make some effort to ensure cell balancing, if it seems possible to achive:
	if c.fullcharge_try and residual.iloc[0] < 0:
		i = residual.index.get_loc(residual.index[residual > 0][0])
		s = 0
		while i > 0:
			i -= 1
			s -= residual.iloc[i]
			if s > 1:  # kWh, maybe make this configureable?
				bor.iloc[i] = c.battery_capacity
				break

	# Make sure, that the system remains solveable:
	bat_content = c.battery_capacity - c.battery_free
	# LOCAL CHANGE (see README.md 2, 2a): Only surplus can build up the reserve,
	# and only as much as fits. Summing the full production ignores that the
	# house lives on the same energy and that a full battery spills the rest,
	# so the cap admitted reserve levels that were reachable only by buying
	# the household load from the grid. Tracking the level slot by slot is
	# what saturation needs - a cumulative sum cannot express it.
	#
	# The step is capped at what the battery can actually take in one slot.
	# Energy alone is not enough: with a lot of PV and little charging power
	# the imagined level outruns the real one, and the reserve then demands a
	# state of charge that cannot be reached in time - leaving the model with
	# no solution at all, which means no schedule rather than a worse one
	# (Ansfelden 22.09.2026: 14.94 kWh demanded for 13:45, 9.58 kWh reachable
	# at 4.1 kW; hours without any schedule on two consecutive days).
	#
	# Upwards only, on purpose. A discharge step that falls faster than the
	# battery really can only lowers the level, which makes the cap more
	# conservative - it can never admit a demand that is out of reach.
	surplus = parameters.dc_production - parameters.consumption / c.ac_efficiency
	# LOCAL CHANGE (see README.md 2c): the step uses the model's own losses
	# below (free up to 0.1C, battery_resistance up to 0.2C, twice that
	# above), not a flat 2 * battery_resistance. The flat rate put the cap
	# below what the model reaches; the model exported the difference while
	# the battery stayed short of its target (Linz 26.10.2026: 0.18 kW in
	# every sunny slot, the executor then capped charging and sent every
	# cloud gap's sun into the grid).
	stufe = c.battery_capacity / 10
	r = c.battery_resistance
	def charge_from(s):
		# battery power p with p + losses(p) = s
		if s <= stufe:
			return max(s, 0.0)
		if s <= stufe * (2 + r):
			return (s + r * stufe) / (1 + r)
		return (s + 3 * r * stufe) / (1 + 2 * r)
	def discharge_for(d):
		# battery power p with p - losses(p) = d
		if d <= stufe:
			return max(d, 0.0)
		if d <= stufe * (2 - r):
			return (d - r * stufe) / (1 - r)
		return (d - 3 * r * stufe) / (1 - 2 * r)
	steps = pd.Series(
		[(charge_from(s) if s > 0 else -discharge_for(-s)) * p2e for s in surplus.values],
		index=surplus.index)
	max_step = c.battery_power_limit * p2e
	# LOCAL CHANGE (see README.md 3): an optional charge target. The config
	# returns a minimum content per slot (0 where it has no wish); it enters
	# the reserve here, BEFORE the cap below, so it is held to what surplus
	# can reach without buying - like every other part of the reserve.
	# Without the method nothing changes.
	ladeziel = getattr(c, 'ladeziel', None)
	# LOCAL CHANGE (see README.md 5): optional grid charging in chosen slots.
	# The config returns a lower bound for dc_p per slot (<= 0, kW DC) or
	# None; None keeps the model exactly as without it.
	netzladen = getattr(c, 'netzladen', None)
	dc_lb = netzladen(parameters, surplus) if netzladen is not None else None
	ziel = ladeziel(parameters, surplus) if ladeziel is not None else None
	if ziel is not None and dc_lb is None:
		bor = bor.clip(lower=ziel)
	# LOCAL CHANGE (see README.md 2b): the level at the END of each slot,
	# because bor bounds battery_free[i], which is the state after slot i.
	# With the start level a demand equal to it allowed no discharge in that
	# slot, and the house bought its load from the grid instead.
	level = bat_content
	reachable = []
	for step in steps.values:
		level = min(c.battery_capacity, max(0.0, level + min(step, max_step)))
		reachable.append(level)
	bor.clip(upper=pd.Series(reachable, index=parameters.index), inplace=True)
	if ziel is not None and dc_lb is not None:
		# LOCAL CHANGE (see README.md 5): the charge target may use the grid
		# where the config allows it - its own reachability counts the house
		# from the grid and the battery charging from PV plus grid there. The
		# reserve keeps the cap above: it never buys.
		level = bat_content
		reachable_netz = []
		for step, pv, lb in zip(steps.values, parameters.dc_production.values, dc_lb.values):
			if lb < 0:
				step = charge_from(pv - lb) * p2e
			level = min(c.battery_capacity, max(0.0, level + min(step, max_step)))
			reachable_netz.append(level)
		ziel = ziel.clip(upper=pd.Series(reachable_netz, index=parameters.index))
		bor = bor.clip(lower=ziel)

	battery_free_ub = c.battery_capacity - bor
	battery_free_ub.index = parameters.i

	battery_free_lb = (residual.clip(lower=0).cumsum() + c.battery_free).clip(upper=0)
	battery_free_lb.index = parameters.i

	# Manipulation for better numerical properties (ie use battery early)
	price_mask = (parameters.feedin_price / 1e6).cumsum()
	parameters.feedin_price += price_mask
	parameters.consumption_price -= price_mask

	if log_performance: print('After parameters:', start_time.now())

	battery_free = parameters.i.map(lambda i: Variable('battery_free' + i, lb = battery_free_lb[i], ub = battery_free_ub[i]))
	if c.fullcharge_try:
		battery_free[len(battery_free)-1] = 0
	else:
		# LOCAL CHANGE (see README.md 4): half full at the end, but never more
		# than the battery can reach from PV alone - holding what it has and
		# taking every surplus step. Starting below half with little PV the
		# fixed half was out of reach: no solution without grid charging, a
		# purchase made only for the end condition with it. Wherever half is
		# reachable nothing changes.
		level = bat_content
		for step in steps.values:
			level = min(c.battery_capacity, level + min(max(step, 0.0), max_step))
		battery_free.iloc[len(battery_free)-1] = c.battery_capacity - min(c.battery_capacity / 2, level)
	battery_p_pos = parameters.i.map(lambda i: Variable('battery_p_pos' + i, lb = 0, ub = c.battery_power_limit))
	battery_p_neg = parameters.i.map(lambda i: Variable('battery_p_neg' + i, lb = 0, ub = c.battery_power_limit))
	grid_p_pos = pd.Series(index=parameters.index, data=pd.RangeIndex(stop=len(parameters)).map(
		lambda i: Variable('grid_p_pos_' + str(i), lb = 0,
			ub = min(parameters.feedin_limit.iloc[i], c.ac_limit - parameters.consumption.iloc[i]))))
	grid_p_neg = parameters.i.map(lambda i: Variable('grid_p_neg' + i, lb = 0))
	discard_p_ub = pd.Series(index=parameters.i, data=parameters.dc_production.values)
	discard_p = parameters.i.map(lambda i: Variable('discard_p' + i, lb = 0, ub = discard_p_ub[i]))

	# Since we can't do proper internal resistance in a linear model,
	# we assume that (dis)charging below 0.1C is free and above we have
	# (linear) losses with one step. These variables define the loss part:
	battery_high1_p  = parameters.i.map(lambda i: Variable('battery_high1_p' + i, lb = 0, ub = c.battery_capacity / 10))
	# The upper bound is important to prevent unphysical results.
	# See comment at the constraint below.
	battery_high2_p  = parameters.i.map(lambda i: Variable('battery_high2_p' + i, lb = 0, ub = max(0, c.battery_power_limit - c.battery_capacity / 5)))

	dc_p = parameters.dc_production + battery_p_pos - battery_p_neg - discard_p - c.battery_resistance * battery_high1_p - 2 * c.battery_resistance * battery_high2_p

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
		# Der Heizstab hängt auf der AC-Seite, 'discard' ist DC — deshalb
		# die Obergrenze in DC umrechnen. Mehr als abgeregelt wird, kann er
		# ohnehin nicht bekommen (Nebenbedingung unten).
		heater_ub_dc = heizstab_max_kw / c.ac_efficiency
		# Wärme NUR aus echtem Überschuss: was die PV über den Hausverbrauch
		# hinaus liefert. Ohne diese Schranke deckt das Modell den
		# Hausverbrauch aus der Batterie und schickt dafür die PV in den
		# Puffer — netto wandert gespeicherte Energie in die Wärme. Formal
		# ist das kein Batteriestrom im Heizstab, wirtschaftlich schon, und
		# es ist eine schlechte Wette: Der Gewinn ist der Wärmewert über der
		# Einspeisevergütung (Grünbach, 14.09.2026: +3,19 ct/kWh), der
		# Verlust bei zu hoher PV-Prognose der Bezugspreis abzüglich
		# Wärmewert (−8,13 ct/kWh) — die Energie muss abends zurückgekauft
		# werden. Das entscheidet ein Betreiber nicht je Tag neu, deshalb
		# eine harte Schranke und keine Frage der Bewertung.
		ueberschuss_dc = pd.Series(
			index=parameters.i,
			data=(
				parameters.dc_production - parameters.consumption / c.ac_efficiency
			).clip(lower=0.0).values,
		)
		heater_p = parameters.i.map(lambda i: Variable(
			'heater_p' + i, lb = 0,
			ub = min(discard_p_ub[i], heater_ub_dc, ueberschuss_dc[i])))
	else:
		heater_p = pd.Series(0.0, index=parameters.i.index)

	battery_p_max_var = Variable('battery_p_max', lb = 0)
	grid_p_max_var = Variable('grid_p_max', lb = 0)
	battery_p_max = pd.Series(battery_p_max_var, index=battery_p_neg.index)
	grid_p_max = pd.Series(grid_p_max_var, index=battery_p_neg.index)    
	if log_performance: print('After variables:', start_time.now())

	battery_p_max_constr = (battery_p_max - battery_p_neg - battery_p_pos).map(lambda ex: Constraint(ex, lb = 0))
	# This constraint for battery losses is not completely correct:
	# When consumption prices are (deeply) negative, the solver might increase
	# battery_p_pos and battery_p_neg and artificially maximize battery losses.
	# However, it shouldn't be too bad so long as battery_high2_p is bounded reasonably.
	battery_high_p_constr = (battery_p_pos + battery_p_neg - battery_high1_p - battery_high2_p).map(lambda ex: Constraint(ex, lb = 0, ub = c.battery_capacity / 10))
	grid_p_max_constr = (grid_p_max - grid_p_pos).map(lambda ex: Constraint(ex, lb = 0))

	ac_constr = (dc_p * c.ac_efficiency + grid_p_neg - parameters.consumption - grid_p_pos).map(lambda ex: Constraint(ex, lb = 0, ub = 0))

	battery_constr = ((battery_p_pos - battery_p_neg) * c.time_res / 3600 - battery_free + battery_free.shift(fill_value=c.battery_free)).map(lambda ex: Constraint(ex, lb = 0, ub = 0))

	if log_performance: print('After constraints', start_time.now())

	model = Model()
	model.add(battery_p_max_constr)
	model.add(grid_p_max_constr)
	if c.no_grid_charging:
		if dc_lb is None:
			dc_constr = dc_p.map(lambda ex: Constraint(ex, lb = 0))
		else:
			# LOCAL CHANGE (see README.md 5): below zero where grid charging
			# is allowed, bounded by the configured grid power.
			dc_constr = pd.Series(
				[Constraint(ex, lb = float(lb)) for ex, lb in zip(dc_p.values, dc_lb.values)],
				index=dc_p.index)
		model.add(dc_constr)
	model.add(ac_constr)
	model.add(battery_constr)
	model.add(battery_high_p_constr)
	if heizstab_aktiv:
		# Der Heizstab bekommt höchstens, was abgeregelt wird …
		model.add((discard_p - heater_p).map(lambda ex: Constraint(ex, lb = 0)))
		# … und je Tag nicht mehr, als der Puffer noch aufnimmt. Bewusst JE
		# TAG und nicht über den ganzen Horizont: Der Puffer ist kein Vorrat,
		# der einmal gefüllt wird — über Nacht kühlt er aus und wird
		# leergezapft, am nächsten Tag ist also wieder Platz. Mit einer
		# einzigen Schranke über 48 Stunden sparte das Modell die Kapazität
		# für den sonnigsten Tag auf und ließ die Wärme heute liegen, obwohl
		# sie bis dahin ohnehin verloren geht (Grünbach, 13.09.2026: 18,4 kWh
		# geplant, davon 0 für heute und alles für übermorgen).
		#
		# Für jeden Tag dieselbe Schranke: Sie kommt aus der gemessenen
		# Puffertemperatur und gilt damit exakt für heute. Für die Folgetage
		# ist sie eine Annahme — genauer ginge es nur mit einem Verlust- und
		# Zapfmodell des Puffers, und die Planung wird ohnehin jede Minute
		# neu gerechnet, sobald die nächste Messung vorliegt.
		tage = pd.Series(heater_p.index.date, index=heater_p.index)
		for tag, gruppe in heater_p.groupby(tage):
			model.add(Constraint(
				gruppe.sum() * c.ac_efficiency * p2e, ub = heizstab_budget_kwh,
				name = f'heizstab_budget_{tag}'))
	ziel = ((grid_p_pos * parameters.feedin_price).sum() -
		(grid_p_neg * parameters.consumption_price).sum() -
		battery_p_max_var * c.max_battery_cost - grid_p_max_var * c.max_grid_cost -
		battery_p_pos.sum() * c.battery_cost * c.time_res / 3600 -
		battery_high2_p.sum() * c.battery_cost * c.time_res / 3600)
	if heizstab_aktiv:
		# Wärme zum vereinbarten Wert — dieselbe Einheit wie die Preisterme
		# oben (feedin_price trägt p2e bereits in sich, siehe parameters).
		ziel = ziel + heater_p.sum() * heizstab_waermewert * c.ac_efficiency * p2e
	model.objective = Objective(ziel, direction='max')
	status = model.optimize()
	# LOCAL CHANGE (see README.md 6): Ohne optimale Lösung stehen in den
	# Variablen keine Werte (primal = None), und die Tabelle unten scheiterte
	# an "None - None" — eine Fehlermeldung, die nichts erklärt. Der Status
	# sagt, woran es lag (infeasible, unbounded, …).
	if status != 'optimal':
		raise RuntimeError(f"Optimierung ohne Lösung — Solver-Status: {status}")

	if log_performance: print('After optimization:', start_time.now())

	timetable = pd.DataFrame({'grid_p' : extract_values(grid_p_pos) - extract_values(grid_p_neg),
		'PV' : parameters.dc_production,
		'consumption' : parameters.consumption,
		'battery_p' : extract_values(battery_p_pos) - extract_values(battery_p_neg),
#		'battery_high_p' : extract_values(battery_high_p),  # Only useful for debugging
		'battery' : extract_values(battery_free),
		'battery_ub' : battery_free_ub.values,
		'discard' : extract_values(discard_p),
		'heater' : extract_values(heater_p) if heizstab_aktiv else 0.0,
		'ac_price' : ac_constr.map(lambda x: -x.dual) * 3600 / c.time_res,
		'bat_price' : battery_constr.map(lambda x: x.dual),
		'dc_price' : discard_p.map(lambda x: -x.dual) * 3600 / c.time_res,
		'feedin_price' : parameters.feedin_price * 3600 / c.time_res,
		'consumption_price' : parameters.consumption_price * 3600 / c.time_res,
		'feedin_limit' : parameters.feedin_limit})

	return timetable
