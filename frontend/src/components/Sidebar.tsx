import { NavLink } from 'react-router-dom';
import { LayoutDashboard, Globe } from 'lucide-react';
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

        <button 
          className={styles.navItem}
          onClick={() => {
            const mapEl = document.querySelector('.cesium-viewer');
            if (mapEl) {
              mapEl.scrollIntoView({ behavior: 'smooth', block: 'start' });
            }
          }}
        >
          <Globe size={20} className={styles.icon} />
          <span>3D Digital Twin</span>
        </button>
      </nav>
    </aside>
  );
}
