/**
 * src/pages/LoginPage.tsx
 * =======================
 * Full-screen glassmorphism login page.
 * On success → redirects to dashboard (/). 
 * Wrong credentials → clear error message, no crash.
 */

import { useState, type FormEvent } from 'react';
import { useNavigate, Link } from 'react-router-dom';
import { Mail, LockKeyhole, Eye, EyeOff, CircleAlert, LogIn, Scan } from 'lucide-react';
import { ICON_SIZES, ICON_STROKE } from '../components/IconSystem';
import { useAuth } from '../context/AuthContext';
import styles from './auth.module.css';

export default function LoginPage() {
  const navigate = useNavigate();
  const { signIn, session } = useAuth();

  // If already authenticated, go straight to dashboard
  if (session) {
    navigate('/', { replace: true });
    return null;
  }

  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);

    const emailRe = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
    if (!email.trim()) {
      setError('Email is required.');
      return;
    }
    if (!emailRe.test(email.trim())) {
      setError('Please enter a valid email address.');
      return;
    }
    if (!password) {
      setError('Password is required.');
      return;
    }

    setLoading(true);
    const { error: authError } = await signIn(email.trim(), password);
    setLoading(false);

    if (authError) {
      // Supabase returns "Invalid login credentials" for wrong password
      if (
        authError.message.toLowerCase().includes('invalid login credentials') ||
        authError.message.toLowerCase().includes('invalid email or password') ||
        authError.status === 400
      ) {
        setError('Incorrect email or password. Please try again.');
      } else if (authError.message.toLowerCase().includes('email not confirmed')) {
        setError('Please confirm your email address before signing in.');
      } else {
        setError(authError.message || 'Sign in failed. Please try again.');
      }
      return;
    }

    navigate('/', { replace: true });
  };

  return (
    <div className={styles.authRoot}>
      {/* Animated background */}
      <div className={styles.bgGrid} aria-hidden="true" />
      <div className={styles.bgBlob1} aria-hidden="true" />
      <div className={styles.bgBlob2} aria-hidden="true" />
      <div className={styles.bgBlob3} aria-hidden="true" />

      {/* Glassmorphism card */}
      <div className={styles.card} role="main">
        {/* Brand */}
        <div className={styles.brandSection}>
          <div className={styles.brandIcon} aria-hidden="true">
            <Scan size={26} color="#fff" strokeWidth={1.8} />
          </div>
          <span className={styles.brandName}>UrbanLensAI</span>
          <span className={styles.brandTagline}>Pune Urban Heat Digital Twin</span>
          <span className={styles.accessBadge}>
            <span className={styles.accessBadgeDot}></span>
            Municipal Dashboard Access
          </span>
        </div>

        <p className={styles.formTitle}>Sign in to your account</p>

        {/* Error banner */}
        {error && (
          <div className={styles.errorBanner} role="alert" id="login-error">
            <CircleAlert size={ICON_SIZES.md} strokeWidth={ICON_STROKE} style={{ flexShrink: 0, marginTop: 1 }} />
            <span>{error}</span>
          </div>
        )}

        <form onSubmit={handleSubmit} noValidate>
          <div className={styles.fieldGroup}>
            {/* Email */}
            <div className={styles.field}>
              <label htmlFor="login-email" className={styles.label}>Email address</label>
              <div className={styles.inputWrapper}>
                <Mail size={ICON_SIZES.md} strokeWidth={ICON_STROKE} className={styles.inputIcon} />
                <input
                  id="login-email"
                  type="email"
                  autoComplete="email"
                  placeholder="you@example.com"
                  className={styles.input}
                  value={email}
                  onChange={(e) => { setEmail(e.target.value); setError(null); }}
                  disabled={loading}
                  required
                />
              </div>
            </div>

            {/* Password */}
            <div className={styles.field}>
              <label htmlFor="login-password" className={styles.label}>Password</label>
              <div className={styles.inputWrapper}>
                <LockKeyhole size={ICON_SIZES.md} strokeWidth={ICON_STROKE} className={styles.inputIcon} />
                <input
                  id="login-password"
                  type={showPassword ? 'text' : 'password'}
                  autoComplete="current-password"
                  placeholder="••••••••"
                  className={styles.input}
                  value={password}
                  onChange={(e) => { setPassword(e.target.value); setError(null); }}
                  disabled={loading}
                  required
                  style={{ paddingRight: '2.75rem' }}
                />
                <button
                  type="button"
                  className={styles.eyeBtn}
                  onClick={() => setShowPassword((v) => !v)}
                  aria-label={showPassword ? 'Hide password' : 'Show password'}
                  tabIndex={-1}
                >
                  {showPassword ? (
                    <EyeOff size={ICON_SIZES.md} strokeWidth={ICON_STROKE} />
                  ) : (
                    <Eye size={ICON_SIZES.md} strokeWidth={ICON_STROKE} />
                  )}
                </button>
              </div>
            </div>
          </div>

          <button
            id="login-submit-btn"
            type="submit"
            className={styles.submitBtn}
            disabled={loading}
          >
            {loading ? (
              <>
                <span className={styles.spinner} />
                Signing in…
              </>
            ) : (
              <>
                <LogIn size={ICON_SIZES.md} strokeWidth={ICON_STROKE} />
                <span>Sign In</span>
              </>
            )}
          </button>
        </form>

        <div className={styles.divider}>or</div>

        <p className={styles.footerText}>
          Don't have an account?{' '}
          <Link to="/signup" className={styles.footerLink} id="go-to-signup">
            Create one
          </Link>
        </p>
      </div>
    </div>
  );
}
