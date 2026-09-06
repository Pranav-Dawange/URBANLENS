import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath('database/db_utils.py')))
import database.db_utils as dbu

wards = dbu.get_all_wards()
print('\nTop 10 Priority Wards for Heat-Mitigation Investment:')
print('-' * 95)
print(f'{"Ward Name":<35} | {"Score":<6} | {"LST(C)":<7} | {"NDVI":<5} | {"Pop Density":<11} | {"Pixels" :<6}')
print('-' * 95)

for w in wards[:10]:
    print(f'{w["ward_name"]:<35} | {w["priority_score"]:.4f} | {w["mean_predicted_lst"]:>7.2f} | {w["mean_ndvi"]:>5.3f} | {w["mean_population"]:>11.1f} | {w["pixel_count"]:>6,}')
