import joblib
import traceback

print('Attempting to load...')
try:
    joblib.load('models/urbanlens_shap_explainer.pkl')
    print('Success!')
except Exception as e:
    print('Failed:')
    traceback.print_exc()
