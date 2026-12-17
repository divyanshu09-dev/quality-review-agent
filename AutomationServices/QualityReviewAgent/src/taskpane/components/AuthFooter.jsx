const MESSAGES = {
  checking: "Checking your sign-in…",
  "signing-in": "Complete sign-in in the window that opened…",
  unauthenticated: "Sign in to AutomationServices to use this add-in.",
};

const AuthFooter = ({ auth }) => {
  if (auth.authenticated) return null;

  const showButton = auth.status !== "checking" && auth.status !== "signing-in";
  const message = auth.error || MESSAGES[auth.status] || MESSAGES.unauthenticated;

  return (
    <div className={`auth-footer ${auth.error ? "auth-footer-error" : ""}`} role="region" aria-label="Sign-in status">
      <div className="auth-footer-message" aria-live="polite">
        {message}
      </div>
      {showButton && (
        <button className="auth-signin-btn" onClick={auth.isWordOnline ? auth.trySignInPopup : auth.signIn}>
          Sign In
        </button>
      )}
    </div>
  );
};

export default AuthFooter;
