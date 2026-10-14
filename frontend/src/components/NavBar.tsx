import styles from './NavBar.module.css';
import { Sparkles } from 'lucide-react';

interface NavBarProps {
  backendStatus: 'checking' | 'connected' | 'error';
}

export default function NavBar({ backendStatus }: NavBarProps) {
  const statusLabel =
    backendStatus === 'connected'
      ? 'Backend Connected'
      : backendStatus === 'error'
      ? 'Backend Offline'
      : 'Connecting…';

  const statusClass =
    backendStatus === 'connected'
      ? styles.statusOk
      : backendStatus === 'error'
      ? styles.statusErr
      : styles.statusChecking;

  return (
    <header className={styles.headerWrapper}>
      {/* Sleek top brand accent border */}
      <div className={styles.topAccentBar} />

      {/* Main Top Nav */}
      <nav className={styles.nav}>
        {/* Brand Group */}
        <div className={styles.brandGroup}>
          <div className={styles.brandIconWrap} title="UrbanLensAI">
            <Sparkles size={18} className={styles.brandIcon} />
          </div>
          <div className={styles.titleStack}>
            <div className={styles.platformSub}>
              <span>URBAN HEAT & CLIMATE ANALYTICS</span>
              <span className={styles.bullet}>•</span>
              <span className={styles.locationTag}>PUNE DIGITAL TWIN</span>
            </div>
            <div className={styles.portalTitleRow}>
              <span className={styles.portalTitle}>UrbanLensAI</span>
              <span className={styles.projectBadge}>ANALYTICS & SIMULATION</span>
            </div>
          </div>
        </div>

        {/* Backend Connectivity Status */}
        <div className={styles.navMeta}>
          <div className={`${styles.status} ${statusClass}`}>
            <span className={styles.statusDot} />
            {statusLabel}
          </div>
        </div>
      </nav>
    </header>
  );
}
