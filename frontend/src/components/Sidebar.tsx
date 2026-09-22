import { NavLink, useNavigate } from 'react-router-dom';
import { LayoutDashboard, Globe, Map, Flame, Scale, FlaskConical, Bot, LogOut, UserCircle2, Scan } from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import styles from './Sidebar.module.css';

export default function Sidebar() {
  const { user, signOut } = useAuth();
  const navigate = useNavigate();

  const handleLogout = async () => {
    await signOut();
    navigate('/login', { replace: true });
  };

  return (
    <aside className={styles.sidebar}>
      <div>
        <div className={styles.brandSection}>
          <div className={styles.brandHeader}>
            <div className={styles.brandIcon} aria-hidden="true">
              <Scan size={16} color="#fff" strokeWidth={2} />
            </div>
            <span className={styles.brandName}>UrbanLensAI</span>
          </div>
          <div className={styles.accessBadge}>
            <span className={styles.accessBadgeDot}></span>
            Municipal Dashboard Access
          </div>
        </div>

        <nav className={styles.nav}>
        <NavLink
          to="/"
          className={({ isActive }) => `${styles.navItem} ${isActive ? styles.active : ''}`}
        >
          <LayoutDashboard size={20} className={styles.icon} />
          <span>Overview</span>
        </NavLink>

        <NavLink
          to="/3d-digital-twin"
          className={({ isActive }) => `${styles.navItem} ${isActive ? styles.active : ''}`}
        >
          <Globe size={20} className={styles.icon} />
          <span>3D Digital Twin</span>
        </NavLink>

        <NavLink
          to="/area-analysis"
          className={({ isActive }) => `${styles.navItem} ${isActive ? styles.active : ''}`}
        >
          <Map size={20} className={styles.icon} />
          <span>Area Analysis</span>
        </NavLink>

        <NavLink
          to="/heat-hotspots"
          className={({ isActive }) => `${styles.navItem} ${isActive ? styles.active : ''}`}
        >
          <Flame size={20} className={styles.icon} />
          <span>Heat Hotspots</span>
        </NavLink>

        <NavLink
          to="/compare-areas"
          className={({ isActive }) => `${styles.navItem} ${isActive ? styles.active : ''}`}
        >
          <Scale size={20} className={styles.icon} />
          <span>Compare Areas</span>
        </NavLink>

        <NavLink
          to="/what-if"
          className={({ isActive }) => `${styles.navItem} ${isActive ? styles.active : ''}`}
        >
          <FlaskConical size={20} className={styles.icon} />
          <span>What-If Simulation</span>
        </NavLink>

        <NavLink
          to="/ask-urbanlensai"
          className={({ isActive }) => `${styles.navItem} ${isActive ? styles.active : ''}`}
        >
          <Bot size={20} className={styles.icon} />
          <span>Ask UrbanLensAI</span>
        </NavLink>
      </nav>
      </div>

      {/* User info + Logout at sidebar bottom */}
      <div className={styles.userSection}>
        <div className={styles.userInfo}>
          <UserCircle2 size={16} className={styles.userIcon} />
          <span className={styles.userEmail} title={user?.email ?? ''}>
            {user?.email ?? ''}
          </span>
        </div>
        <button
          id="sidebar-logout-btn"
          className={styles.logoutBtn}
          onClick={handleLogout}
          title="Sign out"
        >
          <LogOut size={16} />
          <span>Sign Out</span>
        </button>
      </div>
    </aside>
  );
}
