/**
 * src/components/NavBar.tsx
 * =========================
 * Top navigation bar with UrbanLensAI branding and view toggle.
 * Links to two routes: / (Citizen view) and /planner (Planner view).
 */

import { NavLink } from 'react-router-dom';
import styles from './NavBar.module.css';

interface NavBarProps {
  backendStatus: 'checking' | 'connected' | 'error';
}

export default function NavBar({ backendStatus }: NavBarProps) {
  const statusLabel =
    backendStatus === 'connected'
      ? '✓ Backend connected'
      : backendStatus === 'error'
      ? '✗ Backend unreachable'
      : '⟳ Checking…';

  const statusClass =
    backendStatus === 'connected'
      ? styles.statusOk
      : backendStatus === 'error'
      ? styles.statusErr
      : styles.statusChecking;

  return (
    <nav className={styles.nav}>
      {/* Brand */}
      <div className={styles.brand}>
        <span className={styles.brandIcon}>🌡</span>
        <span className={styles.brandName}>UrbanLensAI</span>
        <span className={styles.brandSub}>Pune Digital Twin</span>
      </div>

      {/* View toggle */}
      <div className={styles.links}>
        <NavLink
          to="/"
          end
          className={({ isActive }) =>
            `${styles.link} ${isActive ? styles.linkActive : ''}`
          }
        >
          Citizen View
        </NavLink>
        <NavLink
          to="/planner"
          className={({ isActive }) =>
            `${styles.link} ${isActive ? styles.linkActive : ''}`
          }
        >
          Planner View
        </NavLink>
      </div>

      {/* Backend connectivity indicator */}
      <div className={`${styles.status} ${statusClass}`}>{statusLabel}</div>
    </nav>
  );
}
