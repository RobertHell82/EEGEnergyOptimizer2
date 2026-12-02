import config
import matplotlib.pyplot as plt
plt.ion()
c = config.Config()
c.fetch()
c.log_performance = True

try:
	import opt_optlang as ool
	t_optlang = ool.opt(c, c.forecast.forecast_df.index[0])
except ImportError:
	print("Ignoring optlang, it isn't installed")

try:
	import opt_highs as oh
	t_highs = oh.opt(c, c.forecast.forecast_df.index[0])
except ImportError:
	print("Ignoring HiGHs, it isn't installed")
