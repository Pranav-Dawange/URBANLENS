import { useLocation } from 'react-router-dom';
import styles from './NavBar.module.css';
import { Sparkles, Menu } from 'lucide-react';
import { ICON_SIZES, ICON_STROKE } from './IconSystem';

interface NavBarProps {
  backendStatus: 'checking' | 'connected' | 'error';
  onToggleMobileNav?: () => void;
}

export default function NavBar({ backendStatus, onToggleMobileNav }: NavBarProps) {
  const { pathname } = useLocation();
  const isDarkTwinRoute =
    pathname === '/' ||
    pathname === '/3d-digital-twin' ||
    pathname === '/area-analysis' ||
    pathname === '/compare-areas' ||
    pathname === '/what-if' ||
    pathname === '/budget-allocator' ||
    pathname === '/ask-urbanlensai';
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
    <header className={`${styles.headerWrapper} ${isDarkTwinRoute ? styles.headerDark : ''}`}>
      {/* Sleek top brand accent border */}
      {!isDarkTwinRoute && <div className={styles.topAccentBar} />}

      {/* Main Top Nav */}
      <nav className={styles.nav}>
        {/* Brand Group */}
        <div className={styles.brandGroup}>
          {isDarkTwinRoute && onToggleMobileNav && (
            <button
              type="button"
              className={styles.mobileMenuBtn}
              onClick={onToggleMobileNav}
              aria-label="Toggle navigation menu"
            >
              <Menu size={ICON_SIZES.lg} strokeWidth={ICON_STROKE} />
            </button>
          )}
          <div className={styles.brandIconWrap} title="UrbanLensAI">
            <Sparkles size={ICON_SIZES.lg} strokeWidth={ICON_STROKE} className={styles.brandIcon} />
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
