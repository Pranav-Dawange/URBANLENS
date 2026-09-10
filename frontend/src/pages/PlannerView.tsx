/**
 * src/pages/PlannerView.tsx
 * =========================
 * Ward heat-vulnerability ranking dashboard — scaffold only for now.
 * Ward table/cards, priority bar chart, live temperature panel will be
 * built in the next phase once the scaffold is confirmed working.
 */

import styles from './Page.module.css';

export default function PlannerView() {
  return (
    <main className={styles.page}>
      <div className={styles.placeholder}>
        <h1 className={styles.title}>Ward Priority Dashboard</h1>
        <p className={styles.sub}>
          Ranks all 15 PMC administrative wards by heat-vulnerability
          priority score, incorporating predicted LST, vegetation deficit,
          and population exposure.
        </p>
        <div className={styles.comingSoon}>
          📊 Ward rankings table coming in next phase
        </div>
      </div>
    </main>
  );
}
