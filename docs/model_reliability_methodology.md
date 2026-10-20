# Model Reliability & Uncertainty Map: Methodology & Technical Report

## 1. Executive Summary
UrbanLensAI's temperature projection engine provides 30-meter spatial Land Surface Temperature (LST) predictions across Pune. While point estimates are essential for planning, municipal decision-makers require clear insights into **where the model can be trusted and where uncertainty is elevated**.

The **Model Reliability Map** introduces a dual-metric diagnostic layer:
1. **Residual (Honest Prediction Error):** $\text{actual\_lst} - \text{predicted\_lst}$ per location, quantifying actual deviation on unseen geographic blocks.
2. **Model Uncertainty (Tree Disagreement):** Standard deviation ($\sigma$) across the 100 individual decision trees in the Random Forest ensemble, measuring model consensus.

---

## 2. Spatial Block Cross-Validation Design
### The Spatial Autocorrelation Problem
A standard random train/test split leaks nearby spatial information. Training on 80% of Pune would place most test pixels immediately adjacent to training pixels, leading to artificially low errors (e.g., train RMSE 1.09°C vs. true test RMSE 1.61°C). Evaluating residuals from a deployed model on its own training set creates deceptive over-confidence.

### The Solution: 5-Fold Spatial Block Cross-Validation
- **Grid Partitioning:** Pune's bounding box is divided into a $15 \times 15$ geographic grid based on longitude and latitude (`block_id = lon_block + "_" + lat_block`).
- **GroupKFold ($K=5$):** Groups are defined strictly by `block_id`. In each fold, an entire set of spatial blocks is withheld.
- **Out-of-Fold (OOF) Inference:** A Random Forest model (`n_estimators=100, max_depth=15, min_samples_leaf=5, max_features=0.6, random_state=42`) is trained on four folds and evaluates only the held-out spatial blocks.
- **Honest Metrics:** Every one of the 555,939 pixels receives an honest, out-of-sample prediction and uncertainty value.

---

## 3. Diagnostic Measures & Validation

### Metric 1: Residual Error
- Answers: *"How wrong was the model here?"*
- Formula: $\text{Residual} = \text{LST}_{\text{actual}} - \text{LST}_{\text{predicted}}$
- Diverging color scale clamped symmetrically at $\pm 4.0^\circ\text{C}$:
  - Negative values ($< 0$): Model over-predicts (projected surface temperature is hotter than ground truth).
  - Positive values ($> 0$): Model under-predicts (actual thermal load is higher than model prediction).

### Metric 2: Ensemble Uncertainty (Disagreement)
- Answers: *"How much does the model disagree with itself here?"*
- Formula: $\sigma_{\text{trees}} = \sqrt{\frac{1}{B}\sum_{b=1}^{B} (f_b(\mathbf{x}) - \bar{f}(\mathbf{x}))^2}$, where $B=100$ trees.
- Valid for both baseline analysis and hypothetical **What-If simulations** where ground-truth LST does not exist.

### Empirical Validation: Spearman Correlation & Tertiles
To confirm that tree disagreement reflects true prediction error, we compute:
1. **Spearman Rank Correlation:** Monotonic association between tree standard deviation $\sigma_{\text{trees}}$ and absolute residual $|\text{error}|$.
2. **Confidence Tertiles (High / Medium / Low):** Dividing the distribution of $\sigma_{\text{trees}}$ into three equal tertiles:
   - **High Confidence:** Low tree variance ($\sigma \le t_1$) $\to$ lowest mean error.
   - **Medium Confidence:** Moderate tree variance ($t_1 < \sigma \le t_2$) $\to$ intermediate mean error.
   - **Low Confidence:** High tree variance ($\sigma > t_2$) $\to$ elevated mean error.

---

## 4. Web GIS Delivery: ~150m Grid Aggregation
To prevent browser memory crashes and rendering bottlenecks from streaming 555,939 SVG markers, the backend serves pre-aggregated $\sim 150\text{m}$ grid cells:
$$\Delta\text{Lat} \approx \frac{150\text{m}}{111,000\text{m/deg}} \approx 0.001351^\circ, \quad \Delta\text{Lon} \approx \frac{150\text{m}}{105,250\text{m/deg}} \approx 0.001425^\circ$$
Each cell contains the cell center coordinate, mean residual, mean absolute error, mean standard deviation, confidence classification, and pixel count, delivered in milliseconds and cached via memory TTL.

---

## 5. Key Findings & Limitations
1. **Ward Coverage Gap:** Administrative wards cover 53% of Pune's geographic pixels. The remaining 47% fall outside formal PMC boundaries, including 93 of the top 100 heat hotspots (e.g. industrial areas, peri-urban zones). Ward-level metrics reflect administrative boundaries; pixel-level maps provide comprehensive spatial coverage.
2. **Tree Variance Under-estimation:** Random Forest ensemble disagreement tends to underestimate absolute real-world error due to correlated decision paths. It should be interpreted as an internal model diagnostic rather than a physical error guarantee.
3. **Extreme Heat Regression to the Mean:** Tree ensembles naturally pull extreme values toward leaf averages. Near extreme hotspots (e.g. actual LST $48.77^\circ\text{C}$ vs. predicted $48.30^\circ\text{C}$), the model exhibits slight under-prediction. This is an expected mathematical characteristic of ensemble averaging, not a pipeline bug.
