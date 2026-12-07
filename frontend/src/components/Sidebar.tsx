import { NavLink, useNavigate, useLocation } from 'react-router-dom';
import {
  LayoutDashboard,
  Earth,
  MapPinned,
  GitCompareArrows,
  SlidersHorizontal,
  WalletCards,
  Bot,
  LogOut,
  CircleUserRound,
  PanelLeftClose,
  Landmark,
} from 'lucide-react';
import { ICON_SIZES, ICON_STROKE } from './IconSystem';
import { useAuth } from '../context/AuthContext';
import styles from './Sidebar.module.css';

interface SidebarProps {
  mobileOpen?: boolean;
  onCloseMobile?: () => void;
}

export default function Sidebar({ mobileOpen = false, onCloseMobile }: SidebarProps) {
  const { user, signOut } = useAuth();
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const isDarkTwinRoute =
    pathname === '/' ||
    pathname === '/3d-digital-twin' ||
    pathname === '/area-analysis' ||
    pathname === '/compare-areas' ||
    pathname === '/what-if' ||
    pathname === '/budget-allocator' ||
    pathname === '/ask-urbanlensai';

  const handleLogout = async () => {
    await signOut();
    navigate('/login', { replace: true });
  };

  return (
    <>
      {isDarkTwinRoute && mobileOpen && (
        <div
          className={styles.mobileBackdrop}
          onClick={onCloseMobile}
          aria-hidden="true"
        />
      )}
      <aside className={`${styles.sidebar} ${isDarkTwinRoute ? styles.sidebarDark : ''} ${isDarkTwinRoute && mobileOpen ? styles.sidebarMobileOpen : ''}`}>
        <div className={styles.topSection}>
          {/* Project Branding Header */}
          <div className={styles.brandSection}>
            <div className={styles.brandHeader}>
              <div className={styles.emblemBox}>
                <Landmark size={ICON_SIZES.lg} strokeWidth={ICON_STROKE} className={styles.emblemIcon} />
              </div>
              <div className={styles.brandTextGroup}>
                <div className={styles.brandGov}>PUNE DIGITAL TWIN</div>
                <div className={styles.brandName}>URBANLENS AI</div>
              </div>
              {isDarkTwinRoute && onCloseMobile && (
                <button
                  type="button"
                  className={styles.collapseIconBtn}
                  onClick={onCloseMobile}
                  title="Close navigation"
                  aria-label="Close navigation"
                >
                  <PanelLeftClose size={ICON_SIZES.sm} strokeWidth={ICON_STROKE} />
                </button>
              )}
            </div>
            <div className={styles.deptNotice}>
              <span className={styles.deptNoticeDot}></span>
              <span className={styles.deptNoticeText}>HEAT MITIGATION ANALYTICS</span>
            </div>
          </div>

        {/* Navigation Categories */}
        <nav className={styles.nav} onClick={() => onCloseMobile?.()}>
          <div className={styles.sectionHeader}>SPATIAL & WARD DATA</div>

          <NavLink
            to="/"
            className={({ isActive }) => `${styles.navItem} ${isActive ? styles.active : ''}`}
          >
            <LayoutDashboard size={20} strokeWidth={2} className={styles.icon} />
            <span>Master Overview</span>
          </NavLink>

          <NavLink
            to="/3d-digital-twin"
            className={({ isActive }) => `${styles.navItem} ${isActive ? styles.active : ''}`}
          >
            <Earth size={20} strokeWidth={2} className={styles.icon} />
            <span>3D Digital Twin</span>
          </NavLink>

          <NavLink
            to="/area-analysis"
            className={({ isActive }) => `${styles.navItem} ${isActive ? styles.active : ''}`}
          >
            <MapPinned size={20} strokeWidth={2} className={styles.icon} />
            <span>Ward Area Analysis</span>
          </NavLink>

          <div className={styles.sectionHeader}>DECISION SUPPORT (DSS)</div>

          <NavLink
            to="/compare-areas"
            className={({ isActive }) => `${styles.navItem} ${isActive ? styles.active : ''}`}
          >
            <GitCompareArrows size={20} strokeWidth={2} className={styles.icon} />
            <span>Comparative Assessment</span>
          </NavLink>

          <NavLink
            to="/what-if"
            className={({ isActive }) => `${styles.navItem} ${isActive ? styles.active : ''}`}
          >
            <SlidersHorizontal size={20} strokeWidth={2} className={styles.icon} />
            <span>What-If Scenario Tool</span>
          </NavLink>

          <NavLink
            to="/budget-allocator"
            className={({ isActive }) => `${styles.navItem} ${isActive ? styles.active : ''}`}
          >
            <WalletCards size={20} strokeWidth={2} className={styles.icon} />
            <span>Budget Allocator</span>
          </NavLink>

          <div className={styles.sectionHeader}>SUPPORT & ASSISTANCE</div>

          <NavLink
            to="/ask-urbanlensai"
            className={({ isActive }) => `${styles.navItem} ${isActive ? styles.active : ''}`}
          >
            <Bot size={20} strokeWidth={2} className={styles.icon} />
            <span>Ask UrbanLensAI</span>
          </NavLink>
        </nav>
      </div>

      {/* User Session & Signout */}
      <div className={styles.userSection}>
        <div className={styles.officerCard}>
          <div className={styles.avatarWrap}>
            <div className={styles.userAvatar}>
              <CircleUserRound size={ICON_SIZES.lg} strokeWidth={ICON_STROKE} className={styles.userIcon} />
            </div>
            <span className={styles.onlineDot} aria-label="Online" />
          </div>
          <div className={styles.userMeta}>
            <div className={styles.officerRole}>USER ACCOUNT</div>
            <span className={styles.userEmail} title={user?.email ?? 'admin@urbanlens.ai'}>
              {user?.email || 'admin@urbanlens.ai'}
            </span>
          </div>
        </div>
        <button
          id="sidebar-logout-btn"
          className={styles.logoutBtn}
          onClick={handleLogout}
          title="Sign out"
        >
          <LogOut size={ICON_SIZES.sm} strokeWidth={ICON_STROKE} className={styles.logoutIcon} />
          <span>Sign Out</span>
        </button>
      </div>
    </aside>
    </>
  );
}

