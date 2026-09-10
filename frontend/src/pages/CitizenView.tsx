/**
 * src/pages/CitizenView.tsx
 * =========================
 * Main dashboard — scaffold only for now.
 * Map, search, chat, simulation panels will be added in subsequent prompts.
 */

import styles from './Page.module.css';

export default function CitizenView() {
  return (
    <main className={styles.page}>
      <div className={styles.placeholder}>
        <h1 className={styles.title}>Urban Heat Explorer</h1>
        <p className={styles.sub}>
          Click on the map to explore predicted Land Surface Temperature,
          SHAP explanations, and what-if simulations across Pune.
        </p>
        <div className={styles.comingSoon}>
          🗺 Interactive map coming in next phase
        </div>
      </div>
    </main>
  );
}
