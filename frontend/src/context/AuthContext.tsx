import React, { createContext, useContext, useEffect, useMemo } from 'react';
import { Auth0Provider, useAuth0 } from '@auth0/auth0-react';
import { setAccessTokenGetter } from '../services/api';

const AUTH0_DOMAIN = (import.meta.env.VITE_AUTH0_DOMAIN || '').trim();
const AUTH0_CLIENT_ID = (import.meta.env.VITE_AUTH0_CLIENT_ID || '').trim();
const AUTH0_AUDIENCE = (import.meta.env.VITE_AUTH0_AUDIENCE || '').trim();
const AUTH0_REDIRECT_URI = (import.meta.env.VITE_AUTH0_REDIRECT_URI || '').trim();
const AUTH0_ROLES_CLAIM = (import.meta.env.VITE_AUTH0_ROLES_CLAIM || 'https://oceanis.app/roles').trim();

export const isAuth0Configured = Boolean(AUTH0_DOMAIN && AUTH0_CLIENT_ID);
export const isDevAuthBypass =
  import.meta.env.DEV &&
  String(import.meta.env.VITE_AUTH_DEV_BYPASS || '').trim().toLowerCase() === 'true';

export interface OceanisAuthContextValue {
  isConfigured: boolean;
  isAuthenticated: boolean;
  isLoading: boolean;
  user: { name?: string; email?: string; sub?: string } | undefined;
  roles: string[];
  error: string | null;
  loginWithRedirect: () => Promise<void>;
  logout: () => void;
  getAccessToken: () => Promise<string | null>;
}

const defaultAuthState: OceanisAuthContextValue = {
  isConfigured: false,
  isAuthenticated: false,
  isLoading: false,
  user: undefined,
  roles: [],
  error: null,
  loginWithRedirect: async () => {},
  logout: () => {},
  getAccessToken: async () => null,
};

const OceanisAuthContext = createContext<OceanisAuthContextValue>(defaultAuthState);

const Auth0Bridge: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const {
    isAuthenticated,
    isLoading,
    user,
    error,
    loginWithRedirect,
    logout,
    getAccessTokenSilently,
  } = useAuth0();

  const roles = useMemo(() => {
    if (!user) return [];
    const raw = (user as Record<string, unknown>)[AUTH0_ROLES_CLAIM];
    return Array.isArray(raw) ? raw.map((r) => String(r).toLowerCase()) : [];
  }, [user]);

  const getAccessToken = useMemo(
    () => async (): Promise<string | null> => {
      if (!isAuthenticated) return null;
      try {
        const token = await getAccessTokenSilently({
          authorizationParams: AUTH0_AUDIENCE ? { audience: AUTH0_AUDIENCE } : undefined,
        });
        return token ?? null;
      } catch {
        return null;
      }
    },
    [isAuthenticated, getAccessTokenSilently],
  );

  useEffect(() => {
    setAccessTokenGetter(getAccessToken);
    return () => setAccessTokenGetter(null);
  }, [getAccessToken]);

  const value: OceanisAuthContextValue = useMemo(
    () => ({
      isConfigured: true,
      isAuthenticated,
      isLoading,
      user: user ? { name: user.name, email: user.email, sub: user.sub } : undefined,
      roles,
      error: error ? error.message : null,
      loginWithRedirect: () => loginWithRedirect(),
      logout: () =>
        logout({
          logoutParams: {
            returnTo: AUTH0_REDIRECT_URI || window.location.origin,
          },
        }),
      getAccessToken,
    }),
    [isAuthenticated, isLoading, user, roles, error, loginWithRedirect, logout, getAccessToken],
  );

  return <OceanisAuthContext.Provider value={value}>{children}</OceanisAuthContext.Provider>;
};

export const OceanisAuthProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  if (!isAuth0Configured) {
    return (
      <OceanisAuthContext.Provider value={defaultAuthState}>
        {children}
      </OceanisAuthContext.Provider>
    );
  }

  return (
    <Auth0Provider
      domain={AUTH0_DOMAIN}
      clientId={AUTH0_CLIENT_ID}
      authorizationParams={{
        redirect_uri: AUTH0_REDIRECT_URI || window.location.origin,
        ...(AUTH0_AUDIENCE ? { audience: AUTH0_AUDIENCE } : {}),
      }}
    >
      <Auth0Bridge>{children}</Auth0Bridge>
    </Auth0Provider>
  );
};

export const useOceanisAuth = () => useContext(OceanisAuthContext);

export const ProtectedRoute: React.FC<{
  children: React.ReactNode;
  requiredRoles?: string[];
}> = ({ children, requiredRoles }) => {
  const { isConfigured, isAuthenticated, isLoading, roles, error, loginWithRedirect } = useOceanisAuth();

  if (isLoading) {
    return (
      <div style={{ padding: '2rem', textAlign: 'center' }}>
        <p>Verifying authentication session...</p>
      </div>
    );
  }

  if (isDevAuthBypass && !isAuthenticated) {
    return <>{children}</>;
  }

  if (!isConfigured) {
    return (
      <div style={{ padding: '2rem', maxWidth: 560, margin: '2rem auto', border: '1px solid #334155', borderRadius: 12 }}>
        <h2>Authentication Not Configured</h2>
        <p>Auth0 environment variables (`VITE_AUTH0_DOMAIN`, `VITE_AUTH0_CLIENT_ID`) are not configured for this environment.</p>
      </div>
    );
  }

  if (!isAuthenticated) {
    return (
      <div style={{ padding: '2rem', maxWidth: 560, margin: '2rem auto', border: '1px solid #334155', borderRadius: 12 }}>
        <h2>Sign In Required</h2>
        <p>Please sign in with your OCEANIS account to access this workspace.</p>
        {error && <p style={{ color: '#f87171' }}>{error}</p>}
        <button
          type="button"
          onClick={() => void loginWithRedirect()}
          style={{ marginTop: '1rem', padding: '0.6rem 1.2rem', borderRadius: 8, cursor: 'pointer' }}
        >
          Sign In with Auth0
        </button>
      </div>
    );
  }

  if (requiredRoles && requiredRoles.length > 0) {
    const hasRole = requiredRoles.some((r) => roles.includes(r.toLowerCase()));
    if (!hasRole) {
      return (
        <div style={{ padding: '2rem', maxWidth: 560, margin: '2rem auto', border: '1px solid #7f1d1d', borderRadius: 12 }}>
          <h2>Access Denied (403)</h2>
          <p>Your account does not have the required permissions to view this page.</p>
        </div>
      );
    }
  }

  return <>{children}</>;
};
