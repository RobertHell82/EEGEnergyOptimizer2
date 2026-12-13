import pandas as pd
import numpy as np

def blackoutreserve(parameters, c, battery_end_target, p2e, residual):
	"""
	Calculate dynamic blackout reserve
	This is also used to guarantee early filling of battery when the weather is unstable.
	"""
	bor_limit = np.where(residual > 0, c.max_blackout_reserve, c.battery_capacity)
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

	bor.iloc[-1] = battery_end_target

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
	# The model takes these losses on the AC side, so in DC terms they are
	# 1 / ac_efficiency larger.
	stufe = c.battery_capacity / 10
	r = c.battery_resistance / c.ac_efficiency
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
	# LOCAL CHANGE (see README.md 3, 5): the charge target (minimum content
	# per slot) and grid charging in chosen slots (DC kW the battery may take
	# beyond PV, <= 0). opt() asks the config once and hands both over as
	# columns; absent when the config has no such wish. The charge target
	# enters the reserve here, BEFORE the cap below, so it is held to what
	# surplus can reach without buying - like every other part of the reserve.
	ziel = parameters['ladeziel'] if 'ladeziel' in parameters else None
	dc_lb = parameters['netzladen'] if 'netzladen' in parameters else None
	# LOCAL CHANGE (see README.md 5a): a hook without any allowed slot only
	# gates the model; for the reserve it is the same as no hook.
	if dc_lb is not None and not (dc_lb < 0).any():
		dc_lb = None
	if ziel is not None and dc_lb is None:
		bor = bor.clip(lower=ziel)
	bor.iloc[-1] = battery_end_target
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
	# LOCAL CHANGE (see README.md 4): the end target measured like Harald's own
	# cap - hold what the battery has and add every surplus step - not by the
	# cap above. That one lets the house drain the battery first ("never
	# buy"), and on dark days the end target fell from half to almost empty:
	# the plan then sold at the horizon end what the days after it need.
	level = bat_content
	for step in steps.values:
		level = min(c.battery_capacity, level + min(max(step, 0.0), max_step))
	bor.iloc[-1] = min(battery_end_target, level)
	if ziel is not None and dc_lb is not None:
		# LOCAL CHANGE (see README.md 5): the charge target may use the grid
		# where the config allows it - its own reachability counts the house
		# from the grid and the battery charging from PV plus grid there. The
		# reserve keeps the cap above: it never buys.
		level = bat_content
		reachable_netz = []
		for step, pv, lb in zip(steps.values, parameters.dc_production.values, dc_lb.values):
			if lb < 0:
				# lb is net: the model charges pv - lb into the battery and
				# the meter pays the losses of the whole charge (ac_constr).
				# charge_from() here took them off a second time, and the
				# target was capped below what the model reaches
				# (80 % -> 77.5 %, review 13.12.2026).
				step = (pv - lb) * p2e
			level = min(c.battery_capacity, max(0.0, level + min(step, max_step)))
			reachable_netz.append(level)
		ziel = ziel.clip(upper=pd.Series(reachable_netz, index=parameters.index))
		bor = bor.clip(lower=ziel)

	return bor
