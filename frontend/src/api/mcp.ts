import apiClient from './client'

/** Параметры, с которыми Claude пришёл на страницу «Разрешить доступ» (OAuth 2.1 + PKCE). */
export interface OAuthAuthorizeParams {
  client_id: string
  redirect_uri: string
  code_challenge: string
  code_challenge_method: string
  state?: string | null
  scope?: string | null
  response_type: string
}

export interface OAuthAuthorizeInfo {
  client_name: string
  redirect_host: string
  allowed: boolean
  can_edit?: boolean
  user_name: string
}

export interface ClaudeConnection {
  id: string
  client_name: string
  created_at: string | null
  last_used_at: string | null
}

export interface ClaudeConnections {
  enabled: boolean
  allowed: boolean
  url: string
  connections: ClaudeConnection[]
}

/** После входа вернуть человека на страницу согласия — сюда кладётся адрес. */
export const OAUTH_RETURN_KEY = 'tte_oauth_return'

export const mcpApi = {
  info: (p: OAuthAuthorizeParams) => apiClient.post<OAuthAuthorizeInfo>('/oauth/authorize/info', p).then((r) => r.data),
  approve: (p: OAuthAuthorizeParams) =>
    apiClient.post<{ redirect_to: string }>('/oauth/authorize/approve', p).then((r) => r.data),
  deny: (p: OAuthAuthorizeParams) =>
    apiClient.post<{ redirect_to: string }>('/oauth/authorize/deny', p).then((r) => r.data),
  connections: () => apiClient.get<ClaudeConnections>('/oauth/connections').then((r) => r.data),
  disconnect: (id: string) => apiClient.delete(`/oauth/connections/${id}`).then((r) => r.data),
}

export function readAuthorizeParams(search: string): OAuthAuthorizeParams {
  const q = new URLSearchParams(search)
  return {
    client_id: q.get('client_id') ?? '',
    redirect_uri: q.get('redirect_uri') ?? '',
    code_challenge: q.get('code_challenge') ?? '',
    code_challenge_method: q.get('code_challenge_method') ?? 'S256',
    state: q.get('state'),
    scope: q.get('scope'),
    response_type: q.get('response_type') ?? 'code',
  }
}

/** Адрес возврата после входа: только наша страница согласия, не произвольная ссылка. */
export function takeOAuthReturn(): string | null {
  const value = sessionStorage.getItem(OAUTH_RETURN_KEY)
  sessionStorage.removeItem(OAUTH_RETURN_KEY)
  return value && value.startsWith('/oauth/authorize?') ? value : null
}
