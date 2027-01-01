# --- Key Parameter Upgrades inside breakout_desk.py ---
MIN_AVG_VOL_20D = 500_000   # Liquidity floor (was 200,000)
RSI_MIN = 50.0              # Avoid weak setups (was 48.0)
RSI_MAX = 68.0              # Avoid overextended chases (was 75.0)
MIN_VOL_SURGE = 1.5         # 1.5x 20-day average volume
ATR_SL_MULT = 2.0           # Wider SL buffer (was 1.5)
ATR_T1_MULT = 2.5           # Target 1
ATR_T2_MULT = 4.0           # Target 2

# Example filter block inside your scan loop:
# if avg_vol_20d < MIN_AVG_VOL_20D:
#     continue
# if not (RSI_MIN <= rsi <= RSI_MAX):
#     continue
# if vol_x < MIN_VOL_SURGE:
#     continue
#
# sl = round(entry - ATR_SL_MULT * atr, 2)
# t1 = round(entry + ATR_T1_MULT * atr, 2)
# t2 = round(entry + ATR_T2_MULT * atr, 2)
