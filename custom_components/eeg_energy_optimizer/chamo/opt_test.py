import config
import matplotlib.pyplot as plt
import opt
plt.ion()
c = config.Config()
c.fetch()
c.log_performance = True

try:
	t_highs = opt.opt(c, c.forecast.forecast_df.index[0])
except ImportError:
	print("Ignoring HiGHs, it isn't installed")
