import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
} from 'react';
import { useQueryClient } from '@tanstack/react-query';
import {
  ApiError,
  api,
  clearAllStoredSessions,
  onSessionExpired,
  readStoredSession,
  storeActiveOrg,
  storePrivateAuth,
  storeSampleSession,
} from '../lib/api';
import type {
  AuthResponse,
  LoginRequest,
  OrganizationOut,
  RegisterRequest,
  UserProfile,
} from '../types/api';

export type SessionMode = 'anonymous' | 'sample' | 'authenticated';

interface AuthContextValue {
  mode: SessionMode;
  isLoading: boolean;
  isOnline: boolean;
  sessionExpiredMessage: string | null;
  clearSessionExpiredMessage: () => void;
  user: UserProfile | null;
  organizations: OrganizationOut[];
  activeOrganization: OrganizationOut | null;
  sampleSessionId: string | null;
  authModalOpen: boolean;
  authModalInitialTab: 'signin' | 'register';
  openAuthModal: (tab?: 'signin' | 'register') => void;
  closeAuthModal: () => void;
  login: (payload: LoginRequest) => Promise<AuthResponse>;
  register: (payload: RegisterRequest) => Promise<AuthResponse>;
  logout: () => Promise<void>;
  switchOrganization: (orgId: string) => void;
  createWorkspace: (payload: {
    name: string;
    base_currency?: string;
    rounding_mode?: string;
  }) => Promise<OrganizationOut>;
  enterSampleMode: () => Promise<{ batchId?: string }>;
  resetSampleMode: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const queryClient = useQueryClient();
  const [mode, setMode] = useState<SessionMode>('anonymous');
  const [isLoading, setIsLoading] = useState(true);
  const [isOnline, setIsOnline] = useState(
    typeof navigator !== 'undefined' ? navigator.onLine : true,
  );
  const [user, setUser] = useState<UserProfile | null>(null);
  const [organizations, setOrganizations] = useState<OrganizationOut[]>([]);
  const [activeOrgId, setActiveOrgId] = useState<string | null>(null);
  const [sampleSessionId, setSampleSessionId] = useState<string | null>(null);
  const [sampleOrg, setSampleOrg] = useState<OrganizationOut | null>(null);
  const [authModalOpen, setAuthModalOpen] = useState(false);
  const [authModalInitialTab, setAuthModalInitialTab] = useState<'signin' | 'register'>('signin');
  const [sessionExpiredMessage, setSessionExpiredMessage] = useState<string | null>(null);

  useEffect(() => {
    const handleOnline = () => setIsOnline(true);
    const handleOffline = () => setIsOnline(false);
    window.addEventListener('online', handleOnline);
    window.addEventListener('offline', handleOffline);
    return () => {
      window.removeEventListener('online', handleOnline);
      window.removeEventListener('offline', handleOffline);
    };
  }, []);

  useEffect(() => {
    onSessionExpired((err: ApiError) => {
      if (err.code === 'SAMPLE_SESSION_EXPIRED' || err.code === 'INVALID_SAMPLE_SESSION') {
        clearAllStoredSessions();
        setSampleSessionId(null);
        setSampleOrg(null);
        setMode('anonymous');
        setSessionExpiredMessage(
          'Your sample session expired or was reset. Click "Explore a sample batch" to start a fresh sample workspace.',
        );
      } else {
        clearAllStoredSessions();
        setUser(null);
        setOrganizations([]);
        setActiveOrgId(null);
        setMode('anonymous');
        setSessionExpiredMessage(
          err.message || 'Your session has expired. Please sign in again.',
        );
      }
      queryClient.clear();
    });
    return () => onSessionExpired(null);
  }, [queryClient]);

  // Bootstrap session state from localStorage on load
  useEffect(() => {
    let mounted = true;
    const bootstrap = async () => {
      const stored = readStoredSession();
      if (stored.accessToken) {
        try {
          const me = await api.me();
          if (!mounted) return;
          storePrivateAuth(me.access_token, me.active_organization_id);
          setUser(me.user);
          setOrganizations(me.organizations);
          setActiveOrgId(me.active_organization_id);
          setSampleSessionId(null);
          setSampleOrg(null);
          setMode('authenticated');
        } catch {
          if (!mounted) return;
          clearAllStoredSessions();
          setMode('anonymous');
        } finally {
          if (mounted) setIsLoading(false);
        }
        return;
      }

      if (stored.sampleSessionId) {
        try {
          const settings = await api.getSettings();
          if (!mounted) return;
          setSampleSessionId(stored.sampleSessionId);
          setSampleOrg({
            id: settings.workspace.id,
            name: settings.workspace.name,
            slug: 'sample-workspace',
            base_currency: settings.workspace.base_currency,
            timezone: settings.workspace.timezone,
            retention_days: settings.workspace.retention_days,
            is_sample: true,
            role: settings.workspace.role,
          });
          setMode('sample');
        } catch {
          if (!mounted) return;
          clearAllStoredSessions();
          setSampleSessionId(null);
          setSampleOrg(null);
          setMode('anonymous');
        } finally {
          if (mounted) setIsLoading(false);
        }
        return;
      }

      if (mounted) setIsLoading(false);
    };
    void bootstrap();
    return () => {
      mounted = false;
    };
  }, []);

  const applyPrivateAuth = useCallback(
    (resp: AuthResponse) => {
      clearAllStoredSessions();
      storePrivateAuth(resp.access_token, resp.active_organization_id);
      setSampleSessionId(null);
      setSampleOrg(null);
      setUser(resp.user);
      setOrganizations(resp.organizations);
      setActiveOrgId(resp.active_organization_id);
      setMode('authenticated');
      setSessionExpiredMessage(null);
      queryClient.clear();
    },
    [queryClient],
  );

  const login = useCallback(
    async (payload: LoginRequest) => {
      const resp = await api.login(payload);
      applyPrivateAuth(resp);
      return resp;
    },
    [applyPrivateAuth],
  );

  const register = useCallback(
    async (payload: RegisterRequest) => {
      const resp = await api.register(payload);
      applyPrivateAuth(resp);
      return resp;
    },
    [applyPrivateAuth],
  );

  const logout = useCallback(async () => {
    try {
      await api.logout();
    } catch {
      // ignore logout transport errors
    }
    clearAllStoredSessions();
    setUser(null);
    setOrganizations([]);
    setActiveOrgId(null);
    setSampleSessionId(null);
    setSampleOrg(null);
    setMode('anonymous');
    queryClient.clear();
  }, [queryClient]);

  const switchOrganization = useCallback(
    (orgId: string) => {
      if (mode !== 'authenticated') return;
      storeActiveOrg(orgId);
      setActiveOrgId(orgId);
      queryClient.clear();
    },
    [mode, queryClient],
  );

  const createWorkspace = useCallback(
    async (payload: {
      name: string;
      base_currency?: string;
      rounding_mode?: string;
    }) => {
      const created = await api.createWorkspace(payload);
      setOrganizations((prev) => [...prev, created]);
      storeActiveOrg(created.id);
      setActiveOrgId(created.id);
      queryClient.clear();
      return created;
    },
    [queryClient],
  );

  const enterSampleMode = useCallback(async () => {
    clearAllStoredSessions();
    setUser(null);
    setOrganizations([]);
    setActiveOrgId(null);
    const res = await api.startSampleSession();
    const sid = res.sample_session_id;
    storeSampleSession(sid);
    setSampleSessionId(sid);
    setSampleOrg(
      res.organization ?? {
        id: 'sample',
        name: 'Mehta & Demo Sample Workspace',
        slug: 'sample-workspace',
        base_currency: 'INR',
        timezone: 'Asia/Kolkata',
        retention_days: 1,
        is_sample: true,
        role: 'REVIEWER',
      },
    );
    setMode('sample');
    setSessionExpiredMessage(null);
    queryClient.clear();
    return { batchId: res.batch_id };
  }, [queryClient]);

  const resetSampleMode = useCallback(async () => {
    const res = await api.resetSampleSession();
    if (res?.sample_session_id) {
      storeSampleSession(res.sample_session_id);
      setSampleSessionId(res.sample_session_id);
    }
    if (res?.organization) {
      setSampleOrg(res.organization);
    }
    queryClient.invalidateQueries();
  }, [queryClient]);

  const openAuthModal = useCallback((tab: 'signin' | 'register' = 'signin') => {
    setAuthModalInitialTab(tab);
    setAuthModalOpen(true);
  }, []);

  const closeAuthModal = useCallback(() => {
    setAuthModalOpen(false);
  }, []);

  const activeOrganization = useMemo(() => {
    if (mode === 'sample') return sampleOrg;
    if (mode === 'authenticated') {
      return (
        organizations.find((o) => o.id === activeOrgId) ?? organizations[0] ?? null
      );
    }
    return null;
  }, [mode, sampleOrg, organizations, activeOrgId]);

  const value = useMemo<AuthContextValue>(
    () => ({
      mode,
      isLoading,
      isOnline,
      sessionExpiredMessage,
      clearSessionExpiredMessage: () => setSessionExpiredMessage(null),
      user,
      organizations,
      activeOrganization,
      sampleSessionId,
      authModalOpen,
      authModalInitialTab,
      openAuthModal,
      closeAuthModal,
      login,
      register,
      logout,
      switchOrganization,
      createWorkspace,
      enterSampleMode,
      resetSampleMode,
    }),
    [
      mode,
      isLoading,
      isOnline,
      sessionExpiredMessage,
      user,
      organizations,
      activeOrganization,
      sampleSessionId,
      authModalOpen,
      authModalInitialTab,
      openAuthModal,
      closeAuthModal,
      login,
      register,
      logout,
      switchOrganization,
      createWorkspace,
      enterSampleMode,
      resetSampleMode,
    ],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error('useAuth must be used inside AuthProvider');
  }
  return ctx;
}
