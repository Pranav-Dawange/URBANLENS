import { NavLink } from 'react-router-dom';
import { LayoutDashboard, Globe, Map, Flame, Scale, FlaskConical, Bot, BookOpen } from 'lucide-react';
import styles from './Sidebar.module.css';

export default function Sidebar() {
  return (
    <aside className={styles.sidebar}>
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

        <NavLink
          to="/methodology"
          className={({ isActive }) => `${styles.navItem} ${isActive ? styles.active : ''}`}
        >
          <BookOpen size={20} className={styles.icon} />
          <span>Methodology</span>
        </NavLink>
      </nav>
    </aside>
  );
}
