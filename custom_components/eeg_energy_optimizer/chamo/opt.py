import pandas as pd
import numpy as np
# LOCAL CHANGE (see README.md 0): imported as a package inside Home Assistant,
# as plain modules next to Harald's scripts.
try:
	from .blackoutreserve import blackoutreserve
	from . import model_lp_highs as model
except ImportError:
	from blackoutreserve import blackoutreserve
	import model_lp_highs as model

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

	if c.log_performance: print('Begin:', start_time.now())
	p2e = c.time_res / 3600
	parameters = pd.DataFrame({
		'consumption' : c.consumption(start_time),
		'dc_production' : c.forecast.production(start_time),
		'min_production' : c.forecast.min_production(start_time),
		'consumption_price' : c.consumption_price(start_time),
		'feedin_price' : c.feedin_price(start_time),
		'feedin_limit' : c.feedin_limit(start_time)}
	).resample(pd.Timedelta(seconds=c.time_res)).interpolate(limit_direction='backward')
	parameters.dropna(inplace=True)
	index = parameters.index.to_series()

	# LOCAL CHANGE (see README.md 3, 5): the config's two hooks, asked once
	# with the rastered parameters and the DC surplus per slot. The charge
	# target is a minimum content per slot, grid charging a lower bound of
	# the DC power beyond PV (<= 0, kW). blackoutreserve() and the model read
	# them as columns; without the methods nothing changes.
	surplus = parameters.dc_production - parameters.consumption / c.ac_efficiency
	netzladen = getattr(c, 'netzladen', None)
	ladeziel = getattr(c, 'ladeziel', None)
	dc_lb = netzladen(parameters, surplus) if netzladen is not None else None
	ziel = ladeziel(parameters, surplus) if ladeziel is not None else None
	if dc_lb is not None:
		parameters['netzladen'] = dc_lb
	if ziel is not None:
		parameters['ladeziel'] = ziel

	# LOCAL CHANGE (see README.md 9): the price mask before the prices are
	# copied into data - after it, it never reached the model.
	# Manipulation for better numerical properties (ie use battery early)
	price_mask = (parameters.feedin_price / 1e6).cumsum()
	parameters.feedin_price += price_mask
	parameters.consumption_price -= price_mask

	if c.fullcharge_try:
		battery_end_target = c.battery_capacity
	else:
		try:
			battery_end_target = c.battery_end_target
		except:
			battery_end_target = c.battery_capacity / 2

	data = {'consumption' : parameters.consumption.values * p2e,
		'dc_production' : parameters.dc_production.values * p2e,
		'feedin_limit' : parameters.feedin_limit.values * p2e,
		'feedin_price' : parameters.feedin_price.values,
		'consumption_price' : parameters.consumption_price.values}

	# Calculate dynamic blackout reserve
	# This is also used to guarantee early filling of battery when the weather is unstable.
	residual = data['consumption'] - parameters.min_production * p2e

	data['bor'] = blackoutreserve(parameters, c, battery_end_target, p2e, residual).values

	# LOCAL CHANGE (see README.md 1, 5): what the model needs for the heating
	# rod (the calendar day of each slot for the buffer budget) and for grid
	# charging (AC energy per slot the battery may draw from the grid).
	data['day'] = np.array([t.toordinal() for t in index.dt.date])
	if dc_lb is not None:
		data['ac_to_battery_ub'] = np.clip(-dc_lb.values, 0, None) * p2e * c.dcdc_efficiency / c.acdc_efficiency

	if c.log_performance: print('After parameters:', start_time.now())

	result = model.opt(len(index), c, data, np.full(len(index), p2e), battery_end_target)
	# Keep the order people are used to from older versions:
	timetable = {'grid_p' : result['grid'] / p2e}
	timetable['PV'] = parameters.dc_production
	timetable['consumption'] = parameters.consumption
	timetable['battery_p'] = result['battery_delta'] / p2e
	timetable['battery'] = result['battery']
	# LOCAL CHANGE (see README.md 3): the bound unclipped. Our reserve is
	# 0 (max_blackout_reserve), the charge target and the grid demands
	# live in bor - the clip would hide every one of them from the plan.
	timetable['battery_ub'] = c.battery_capacity - data['bor']
	timetable['discard'] = result['discard'] / p2e
	timetable['heater'] = result['heater'] / p2e
	timetable['ac_price'] = result['ac_price']
	timetable['bat_price'] = result['bat_price']
	timetable['dc_price'] = result['dc_price']
	timetable['feedin_price'] = data['feedin_price']
	timetable['consumption_price'] = data['consumption_price']
	timetable['feedin_limit'] = parameters.feedin_limit

	return pd.DataFrame(timetable, index=index)
