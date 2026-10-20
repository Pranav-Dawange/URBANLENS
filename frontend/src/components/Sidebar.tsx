import { NavLink, useNavigate } from 'react-router-dom';
import { LayoutDashboard, Globe, Map, Flame, Scale, FlaskConical, Landmark, Bot, LogOut, UserCircle2, ShieldCheck } from 'lucide-react';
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
      <div className={styles.topSection}>
        {/* Project Branding Header */}
        <div className={styles.brandSection}>
          <div className={styles.brandHeader}>
            <div className={styles.emblemBox}>
              <Landmark size={18} className={styles.emblemIcon} />
            </div>
            <div className={styles.brandTextGroup}>
              <div className={styles.brandGov}>PUNE DIGITAL TWIN</div>
              <div className={styles.brandName}>URBANLENS AI</div>
            </div>
          </div>
          <div className={styles.deptNotice}>
            <span className={styles.deptNoticeDot}></span>
            <span>HEAT MITIGATION ANALYTICS</span>
          </div>
        </div>

        {/* Navigation Categories */}
        <nav className={styles.nav}>
          <div className={styles.sectionHeader}>SPATIAL & WARD DATA</div>

          <NavLink
            to="/"
            className={({ isActive }) => `${styles.navItem} ${isActive ? styles.active : ''}`}
          >
            <LayoutDashboard size={18} className={styles.icon} />
            <span>Master Overview</span>
          </NavLink>

          <NavLink
            to="/3d-digital-twin"
            className={({ isActive }) => `${styles.navItem} ${isActive ? styles.active : ''}`}
          >
            <Globe size={18} className={styles.icon} />
            <span>3D Digital Twin</span>
          </NavLink>

          <NavLink
            to="/area-analysis"
            className={({ isActive }) => `${styles.navItem} ${isActive ? styles.active : ''}`}
          >
            <Map size={18} className={styles.icon} />
            <span>Ward Area Analysis</span>
          </NavLink>

          <NavLink
            to="/heat-hotspots"
            className={({ isActive }) => `${styles.navItem} ${isActive ? styles.active : ''}`}
          >
            <Flame size={18} className={styles.icon} />
            <span>Heat Hotspots Registry</span>
          </NavLink>

          <NavLink
            to="/model-reliability"
            className={({ isActive }) => `${styles.navItem} ${isActive ? styles.active : ''}`}
          >
            <ShieldCheck size={18} className={styles.icon} />
            <span>Model Reliability</span>
          </NavLink>

          <div className={styles.sectionHeader}>DECISION SUPPORT (DSS)</div>

          <NavLink
            to="/compare-areas"
            className={({ isActive }) => `${styles.navItem} ${isActive ? styles.active : ''}`}
          >
            <Scale size={18} className={styles.icon} />
            <span>Comparative Assessment</span>
          </NavLink>

          <NavLink
            to="/what-if"
            className={({ isActive }) => `${styles.navItem} ${isActive ? styles.active : ''}`}
          >
            <FlaskConical size={18} className={styles.icon} />
            <span>What-If Scenario Tool</span>
          </NavLink>

          <NavLink
            to="/budget-allocator"
            className={({ isActive }) => `${styles.navItem} ${isActive ? styles.active : ''}`}
          >
            <Landmark size={18} className={styles.icon} />
            <span>Budget Allocator</span>
          </NavLink>

          <div className={styles.sectionHeader}>SUPPORT & ASSISTANCE</div>

          <NavLink
            to="/ask-urbanlensai"
            className={({ isActive }) => `${styles.navItem} ${isActive ? styles.active : ''}`}
          >
            <Bot size={18} className={styles.icon} />
            <span>Ask UrbanLensAI</span>
          </NavLink>
        </nav>
      </div>

      {/* User Session & Signout */}
      <div className={styles.userSection}>
        <div className={styles.officerCard}>
          <div className={styles.officerRole}>USER ACCOUNT</div>
          <div className={styles.userInfo}>
            <UserCircle2 size={15} className={styles.userIcon} />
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
          <LogOut size={15} />
          <span>Sign Out</span>
        </button>
      </div>
    </aside>
  );
}

