/**
 * src/pages/SignupPage.tsx
 * ========================
 * Full-screen glassmorphism signup page.
 * Client-side validation: email format, 8+ char password, passwords match.
 * Error handling: email already in use → specific message, never silent failure.
 * Email confirmation is disabled in Supabase, so signup immediately signs the user in.
 */

import { useState, useEffect, type FormEvent } from 'react';
import { useNavigate, Link } from 'react-router-dom';
import {
  Mail,
  Lock,
  Eye,
  EyeOff,
  AlertCircle,
  CheckCircle2,
  Scan,
} from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import styles from './auth.module.css';

/** Returns 1–4 password strength score */
function getPasswordStrength(pw: string): number {
  if (pw.length === 0) return 0;
  let score = 0;
  if (pw.length >= 8) score++;
  if (/[A-Z]/.test(pw)) score++;
  if (/[0-9]/.test(pw)) score++;
  if (/[^A-Za-z0-9]/.test(pw)) score++;
  return score;
}

const strengthLabels = ['', 'Weak', 'Fair', 'Good', 'Strong'];

export default function SignupPage() {
  const navigate = useNavigate();
  const { signUp, session, signOut } = useAuth();
  const [success, setSuccess] = useState(false);

  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [showConfirm, setShowConfirm] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Field-level validation errors
  const [emailErr, setEmailErr] = useState<string | null>(null);
  const [passwordErr, setPasswordErr] = useState<string | null>(null);
  const [confirmErr, setConfirmErr] = useState<string | null>(null);

  // Handle auto-redirect if already authenticated and not signing up.
  // We check !loading to suppress the auto-redirect during the brief moment 
  // where a session is created during signup before we can sign them out.
  useEffect(() => {
    if (session && !success && !loading) {
      navigate('/', { replace: true });
    }
  }, [session, success, loading, navigate]);

  // If redirecting, we can return null to avoid rendering, but ONLY after all hooks are called.
  if (session && !success && !loading) {
    return null;
  }

  const pwStrength = getPasswordStrength(password);

  const validateEmail = (v: string) => {
    const re = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
    if (!v.trim()) return 'Email is required.';
    if (!re.test(v.trim())) return 'Please enter a valid email address.';
    return null;
  };

  const validatePassword = (v: string) => {
    if (!v) return 'Password is required.';
    if (v.length < 8) return 'Password must be at least 8 characters.';
    return null;
  };

  const validateConfirm = (v: string) => {
    if (!v) return 'Please confirm your password.';
    if (v !== password) return 'Passwords do not match.';
    return null;
  };

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);

    // Run all validations
    const eErr = validateEmail(email);
    const pErr = validatePassword(password);
    const cErr = validateConfirm(confirmPassword);
    setEmailErr(eErr);
    setPasswordErr(pErr);
    setConfirmErr(cErr);

    if (eErr || pErr || cErr) return;

    setLoading(true);
    const { error: authError } = await signUp(email.trim(), password);

    if (authError) {
      setLoading(false);
      const msg = authError.message?.toLowerCase() ?? '';
      if (
        msg.includes('user already registered') ||
        msg.includes('already been registered') ||
        msg.includes('email address is already') ||
        msg.includes('already registered') ||
        authError.status === 422
      ) {
        setError(
          'An account with this email address already exists. Try signing in instead.'
        );
      } else if (msg.includes('password should be')) {
        setError(
          'Your password is too weak. Use at least 8 characters with a mix of letters and numbers.'
        );
      } else {
        setError(authError.message || 'Registration failed. Please try again.');
      }
      return;
    }

    // Email confirmation is disabled → session exists immediately.
    // We immediately sign the user out to enforce manual login.
    await signOut();
    setSuccess(true);
    setLoading(false);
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

        <p className={styles.formTitle}>Create your account</p>

        {/* Error banner */}
        {error && (
          <div className={styles.errorBanner} role="alert" id="signup-error">
            <AlertCircle size={16} style={{ flexShrink: 0, marginTop: 1 }} />
            <span>{error}</span>
          </div>
        )}

        {success ? (
          <div style={{ textAlign: 'center', margin: '2rem 0' }} id="signup-success-screen">
            <div style={{ display: 'flex', justifyContent: 'center', marginBottom: '1rem' }}>
              <CheckCircle2 size={56} color="#20b2aa" />
            </div>
            <h3 style={{ color: '#e2f0f9', fontSize: '1.25rem', marginBottom: '0.75rem', fontWeight: 600 }}>Account created successfully</h3>
            <p style={{ color: 'rgba(148, 185, 210, 0.7)', fontSize: '0.9rem', marginBottom: '2rem', lineHeight: 1.5 }}>
              Your account has been created. Please log in with your new credentials to access the dashboard.
            </p>
            <Link to="/login" className={styles.submitBtn} style={{ textDecoration: 'none', display: 'inline-flex', width: 'auto', padding: '0.8rem 2rem', margin: '0 auto' }} id="success-login-btn">
              Go to Login
            </Link>
          </div>
        ) : (
          <form onSubmit={handleSubmit} noValidate>
          <div className={styles.fieldGroup}>
            {/* Email */}
            <div className={styles.field}>
              <label htmlFor="signup-email" className={styles.label}>Email address</label>
              <div className={styles.inputWrapper}>
                <Mail size={16} className={styles.inputIcon} />
                <input
                  id="signup-email"
                  type="email"
                  autoComplete="email"
                  placeholder="you@example.com"
                  className={styles.input}
                  value={email}
                  onChange={(e) => {
                    setEmail(e.target.value);
                    setEmailErr(null);
                    setError(null);
                  }}
                  disabled={loading || success}
                  required
                />
              </div>
              {emailErr && (
                <p className={styles.fieldError} role="alert">
                  <AlertCircle size={12} />
                  {emailErr}
                </p>
              )}
            </div>

            {/* Password */}
            <div className={styles.field}>
              <label htmlFor="signup-password" className={styles.label}>Password</label>
              <div className={styles.inputWrapper}>
                <Lock size={16} className={styles.inputIcon} />
                <input
                  id="signup-password"
                  type={showPassword ? 'text' : 'password'}
                  autoComplete="new-password"
                  placeholder="Min. 8 characters"
                  className={styles.input}
                  value={password}
                  onChange={(e) => {
                    setPassword(e.target.value);
                    setPasswordErr(null);
                    setError(null);
                  }}
                  disabled={loading || success}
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
                  {showPassword ? <EyeOff size={16} /> : <Eye size={16} />}
                </button>
              </div>

              {/* Password strength bar */}
              {password.length > 0 && (
                <>
                  <div className={styles.strengthBar} aria-hidden="true">
                    {[1, 2, 3, 4].map((seg) => (
                      <div
                        key={seg}
                        className={`${styles.strengthSegment} ${pwStrength >= seg ? styles.active : ''}`}
                        data-level={pwStrength}
                      />
                    ))}
                  </div>
                  <p className={styles.strengthLabel}>
                    {strengthLabels[pwStrength]}
                  </p>
                </>
              )}

              {passwordErr && (
                <p className={styles.fieldError} role="alert">
                  <AlertCircle size={12} />
                  {passwordErr}
                </p>
              )}
            </div>

            {/* Confirm password */}
            <div className={styles.field}>
              <label htmlFor="signup-confirm" className={styles.label}>Confirm password</label>
              <div className={styles.inputWrapper}>
                <Lock size={16} className={styles.inputIcon} />
                <input
                  id="signup-confirm"
                  type={showConfirm ? 'text' : 'password'}
                  autoComplete="new-password"
                  placeholder="Repeat your password"
                  className={styles.input}
                  value={confirmPassword}
                  onChange={(e) => {
                    setConfirmPassword(e.target.value);
                    setConfirmErr(null);
                  }}
                  disabled={loading || success}
                  required
                  style={{ paddingRight: '2.75rem' }}
                />
                <button
                  type="button"
                  className={styles.eyeBtn}
                  onClick={() => setShowConfirm((v) => !v)}
                  aria-label={showConfirm ? 'Hide password' : 'Show password'}
                  tabIndex={-1}
                >
                  {showConfirm ? <EyeOff size={16} /> : <Eye size={16} />}
                </button>
              </div>
              {confirmErr && (
                <p className={styles.fieldError} role="alert">
                  <AlertCircle size={12} />
                  {confirmErr}
                </p>
              )}
            </div>
          </div>

          <button
            id="signup-submit-btn"
            type="submit"
            className={styles.submitBtn}
            disabled={loading || success}
          >
            {loading ? (
              <>
                <span className={styles.spinner} />
                Creating account…
              </>
            ) : (
              'Create Account'
            )}
          </button>
        </form>
        )}

        {!success && (
          <>
            <div className={styles.divider}>or</div>
            <p className={styles.footerText}>
              Already have an account?{' '}
              <Link to="/login" className={styles.footerLink} id="go-to-login-link">
                Sign in
              </Link>
            </p>
          </>
        )}
      </div>
    </div>
  );
}
