import { notionTagClass } from '@/lib/notionColors'

export type UserRole = 'admin' | 'mzk_manager' | 'academic_head' | 'finance_manager' | 'mentor' | 'student'
export type NoteVisibility = 'admin_only' | 'admin_and_mzk' | 'all_mentors'

export type PipelineStatus =
  | 'active_work'
  | 'on_visa'
  | 'paused'
  | 'completed_admitted'
  | 'changed_mind'
  | 'lost_applicant'
  | 'refund'
  | 'unpaid'
  | 'transferred_pipeline'
  | 'ielts_retake'
  | 'reapplication'
  | 'problem'
  | 'suspended'
  | 'no_status'

export type DegreeLevel = 'undergraduate' | 'masters' | 'foundation' | 'found_ug'

export type ServiceType =
  | 'proforientation'
  | 'ielts_mock'
  | 'ielts_prep'
  | 'sat_prep'
  | 'portfolio_improvement'
  | 'english_general'

export type ServiceStatus =
  | 'not_started'
  | 'scheduled'
  | 'in_progress'
  | 'completed'
  | 'failed'
  | 'not_applicable'

export type SubmissionStatus =
  | 'not_started'
  | 'documents_prep'
  | 'submitted'
  | 'offer_received'
  | 'rejected'
  | 'enrolled'

export interface User {
  id: string
  name: string
  email: string
  /** Почта для служебных писем (финансисту), если это не адрес входа. */
  notification_email?: string | null
  role: UserRole
  telegram_username?: string
  phone?: string
  is_active: boolean
  must_change_password: boolean
  google_account?: { linked: boolean; emails: string[] }
  /**
   * Специализация ментора — ключи MENTOR_ROLE_LABELS (на бэке MentorRole).
   * Отвечает на вопрос «кто этот человек», тогда как MentorAssignment.role —
   * на вопрос «кого он ведёт». Из неё собирается список «кого назначить».
   *
   * Это подпись, а не право: права живут в `permissions` ниже.
   */
  mentor_specialties?: string[]
  agreement_signature_required?: boolean
  agreement_status?: {
    status: 'not_applicable' | 'pending' | 'signed'
    signed_at?: string | null
  }
  /**
   * Права роли, «ресурс:действие» — из реестра app/core/permissions.py.
   * Приезжают одинаково в /auth/me, в ответ логина и в приём инвайта: всё
   * собирает services/user_payload.py. Необязательное, потому что тот же тип
   * описывает и пользователя из списка /users, где прав нет.
   */
  permissions?: string[]
}

export interface StudentListItem {
  id: string
  full_name: string
  phone: string
  created_at?: string | null
  degree_level: DegreeLevel
  intake_year: number
  city?: string
  pipeline_status?: PipelineStatus
  crm_status?: string | null
  notion_status?: string | null
  notion_status_raw?: string | null
  status_source?: string
  status_sync_state?: string
  notion_linked?: boolean
  days_in_work?: number
  risk_category?: 'suspended' | 'paused' | 'renewal' | null
  is_mine?: boolean
  country?: string | null
  countries?: Array<{
    country: string
    is_primary: boolean
    /** Страна в одном написании («южная корея» → «Корея») — по ней фильтр «Страна». */
    canonical?: string
    flag_emoji?: string
    flag_url?: string
  }>
  /** Заявки в статусе «Оффер»/«Зачислен» и день отметки оффера (16.11.2026). */
  offers?: Array<{ university: string | null; country: string | null; status: string }>
  offer_date?: string | null
  mentors?: string[]
  notion_people_keys?: string[]
  notion_responsible_ids?: string[]
  mzk_manager_name?: string | null
  responsible_count?: number
  responsibles?: ResponsibleUser[]
  services_summary?: {
    total: number
    in_progress: number
    scheduled: number
    completed: number
    items: Array<{
      id: string
      service_type: ServiceType
      status: ServiceStatus
      assigned_mentor_id?: string | null
      assigned_staff_id?: string | null
      assigned_mentor_name?: string | null
      deadline?: string | null
    }>
  }
  has_portal_access?: boolean
  roadmap?: {
    id?: string | null
    name?: string | null
    progress?: number | null
    tasks_total?: number
    tasks_done?: number
  }
  open_tasks_count?: number
  has_overdue_tasks?: boolean
  has_open_complaints?: boolean
  next_meeting?: {
    id: string
    title: string
    starts_at: string
  } | null
  telegram?: {
    linked: boolean
    chat_id?: string | null
    pending_signals: number
  }
  documents_unverified?: number
  last_contact?: {
    source: string
    at: string
  } | null
}

export interface StudentTimelineItem {
  id: string
  at: string
  kind: string
  title: string
  text?: string
  href?: string | null
  source?: string | null
  meta?: Record<string, unknown>
}

export interface StudentTimelineResponse {
  items: StudentTimelineItem[]
  total: number
  limit: number
  offset: number
}

export interface ResponsibleUser {
  id: string
  assignment_id?: string
  name?: string | null
  role?: string
  is_active: boolean
  assignment_status?: 'required' | 'awaiting_signature' | 'assigned' | 'active' | 'paused' | 'replaced' | 'completed' | string
  country_scope?: string | null
  functional_zone?: string | null
  first_task_due_date?: string | null
}

export interface TeamReadiness {
  required_roles: string[]
  ready_roles: string[]
  missing_roles: string[]
  is_ready: boolean
}

/**
 * Роли, которые назначают руками. Это НЕ весь `MENTOR_ROLE_LABELS`: справочник
 * шире, потому что в нём живут и роли из старых данных, а осознанно назначают
 * только эти — четыре менторские роли из регламента МЗК плюс сам МЗК-менеджер.
 *
 * Один список на карточку студента и на общую базу: пока он был выписан в
 * карточке на месте, второй экран уехал на все восемь ролей, и одно и то же
 * действие предлагало разный выбор в зависимости от того, откуда его начали.
 */
export const ASSIGNABLE_MENTOR_ROLES = ['career', 'ielts', 'lead', 'country', 'portfolio', 'mzk'] as const

export const MENTOR_ROLE_LABELS: Record<string, string> = {
  lead: 'Ментор по УП',
  ielts: 'Учитель IELTS',
  sat: 'SAT',
  portfolio: 'Портфолио',
  visa: 'Виза',
  english: 'Английский',
  career: 'Профориентолог',
  country: 'Ментор по стране',
  mzk: 'МЗК',
}

/** В каждой роли ученика может вести несколько сотрудников. */
export const MULTI_MENTOR_ROLES: readonly string[] = Object.keys(MENTOR_ROLE_LABELS)

/**
 * Разложить кандидатов на назначение по тому, заявлены ли они на эту роль.
 *
 * Назначение всегда пишется на аккаунт (`mentor_assignments.mentor_id`), но до
 * сих пор список «кого назначить» был одинаков для всех ролей: под
 * «Профориентолога» предлагались все менторы подряд, и роль уходила наугад.
 * Теперь сверху идут те, у кого эта специализация проставлена.
 *
 * Почему `others` не выбрасываем, а показываем ниже: замена на время отпуска и
 * разовая подстраховка — обычное дело, а пока специализации ещё не проставлены
 * (их заполняют руками), жёсткий фильтр оставил бы список пустым и назначения
 * встали бы совсем. Бэкенд по той же причине специализацию не проверяет
 * (`_load_assignable_mentor`) — это подсказка, а не запрет.
 */
export function splitAssignCandidates<T extends { mentor_specialties?: string[] }>(
  users: T[],
  role: string,
): { matching: T[]; others: T[] } {
  const matching: T[] = []
  const others: T[] = []
  for (const user of users) {
    if (user.mentor_specialties?.includes(role)) matching.push(user)
    else others.push(user)
  }
  return { matching, others }
}

/** Карточка студента на доске распределения — минимум, нужный колонке. */
export interface BoardStudent {
  id: string
  full_name: string
  pipeline_status?: string | null
  crm_status?: string | null
  notion_status?: string | null
  notion_linked?: boolean
  status_source?: 'notion' | 'notion_unlinked' | 'crm'
  /** Поля фильтров доски: она приходит целиком и отбирается на клиенте. */
  intake_year?: number | null
  degree_level?: string | null
  countries?: string[]
  notion_status_raw?: string | null
  status_sync_state?: string
  country?: string | null
  /** Назначение, которое меняет перетаскивание. null — студент ещё ничей. */
  assignment_id: string | null
  assignment_status: string | null
}

/** Колонка доски — один сотрудник. Пустая колонка не ошибка: в неё перетаскивают. */
export interface BoardColumn {
  staff_id: string
  name: string
  user_role: UserRole
  students: BoardStudent[]
}

/**
 * Доска распределения по ОДНОЙ роли. У студента ответственных несколько, и на
 * доске «колонка = сотрудник» карточка не может лежать в двух колонках сразу —
 * поэтому роль часть запроса, а не фильтр поверх общего ответа.
 */
export interface AssignmentBoard {
  role: string
  totals: { students: number; assigned: number; unassigned: number }
  notion_reconciliation?: { active_unlinked_rows: number; platform_without_notion: number }
  columns: BoardColumn[]
  /** Кого забыли назначить на эту роль — первая колонка доски. */
  unassigned: BoardStudent[]
}

/** Вуз в заявке, развёрнутый бэкендом, — минимум для карточки и ссылки. */
export interface ApplicationUniversityRef {
  id: string
  name: string
  country_name?: string | null
  city?: string | null
  photo_url?: string | null
  country_flag_emoji?: string | null
  /** Справочный дедлайн вуза — ориентир, когда у заявки своей даты ещё нет. */
  deadline_note?: string | null
}

export interface Application {
  id: string
  student_id?: string
  contract_id?: string
  country: string
  /** Свободный текст — остаётся ведущим: вуза может не быть в справочнике.
   *  null допустим: так поле очищается через PATCH. */
  university?: string | null
  /** Необязательная привязка к каталогу; есть — значит вуз кликабелен. */
  university_id?: string | null
  university_ref?: ApplicationUniversityRef | null
  program?: string | null
  /** Дедлайн этой подачи (ISO). Пусто — UI берёт справочный из вуза/страны. */
  deadline?: string | null
  submissions_planned: number
  submissions_done: number
  submission_status: SubmissionStatus
  visa_status?: string
  scholarship_target?: boolean
  is_primary: boolean
  lead_mentor_id?: string
}

export interface Service {
  id: string
  student_id?: string
  contract_id?: string
  service_type: ServiceType
  included: boolean
  status: ServiceStatus
  result?: string
  assigned_mentor_id?: string
  assigned_staff_id?: string
  deadline?: string | null
  notes?: string
  portfolio_directions_count?: number
  portfolio_directions_types?: string
  proforientation_specialty?: string
}

export interface Payment {
  id: string
  type: string
  amount: string
  currency: string
  status: string
  paid_at?: string
  mentor_id?: string
  note?: string
  student_id?: string
  student_name?: string
}

export interface Contract {
  id: string
  student_id?: string
  /** Номер договора (миграция 142). */
  number?: string | null
  signed_date?: string
  amount?: string
  currency: string
  payment_plan?: string
  pipeline_status: PipelineStatus
  mzk_manager_id?: string
  mzk_manager_name?: string
  ielts_payment_included: boolean
  english_sum?: string
  english_paid?: string
  client_remaining_amount?: string
  client_remaining_date?: string
  mentor_total_owed?: string
  up_sum?: string | null
  up_paid?: string | null
  proforientation_sum?: string | null
  ielts_exam_fee?: string | null
  mentor_paid?: string | null
  notes?: string
  payments: Payment[]
}

export interface Guardian {
  id: string
  student_id?: string
  full_name: string
  iin?: string
  iin_masked?: string
  phone: string
  email?: string
  relation: string
  is_primary: boolean
}

export interface StudentTask {
  id: string
  /** null у общей задачи, не привязанной к студенту (МЗК ставит менторам). */
  student_id: string | null
  service_id?: string | null
  student_name?: string
  assignee_id?: string | null
  assignee_name?: string | null
  task_text: string
  expected_result?: string | null
  acceptance_criteria?: string | null
  required_documents?: string[] | null
  result_text?: string | null
  evidence_documents?: string[] | null
  priority?: 'low' | 'normal' | 'high' | 'urgent'
  status:
    | 'open'
    | 'awaiting_signature'
    | 'in_progress'
    | 'submitted'
    | 'needs_revision'
    | 'accepted'
    | 'blocked_by_agreement'
    | 'overdue'
    | 'cancelled'
    | 'done'
  created_by: string
  created_at: string
  done_at?: string
  submitted_at?: string | null
  submitted_by?: string | null
  accepted_at?: string | null
  accepted_by?: string | null
  review_note?: string | null
  /** SLA: срок в часах, точный дедлайн и уже начисленная ступень санкции. */
  sla_hours?: number | null
  sla_due_at?: string | null
  sla_penalty_color?: 'yellow' | 'orange' | 'red' | null
  sla_overdue?: boolean
  due_date?: string | null
  due_date_set_by?: string | null
  urgency?: 'none' | 'yellow' | 'orange' | 'red' | 'critical' | null
}

export interface PortfolioProgress {
  id: string
  vpp_group?: string
  first_call_milestone?: string
  deadline_text?: string
  focus_areas: string[]
  status: string
  achievements_count: number
  calls_count: number
  special_notes?: string
}

export type DocType =
  | 'certificate'
  | 'achievement'
  | 'id_scan'
  | 'offer_letter'
  | 'contract_scan'
  | 'addendum_scan'
  | 'transcript'
  | 'resume'
  | 'onboarding'
  | 'other'

export interface Document {
  id: string
  student_id?: string
  uploaded_by?: string
  doc_type: string
  file_name: string
  display_name?: string | null
  file_size: number
  mime_type: string
  source: string
  ai_description?: string
  is_verified: boolean
  visible_to_student?: boolean
  signature_status?: 'none' | 'pending' | 'signed'
  signature_requested_at?: string | null
  signature_viewed_at?: string | null
  signature_signed_at?: string | null
  signature_full_name?: string | null
  uploaded_at: string
}

export const DOC_TYPE_LABELS: Record<DocType, string> = {
  certificate: 'Сертификат',
  achievement: 'Достижение',
  id_scan: 'Скан документа',
  offer_letter: 'Оффер',
  contract_scan: 'Скан договора',
  addendum_scan: 'Скан допсоглашения',
  transcript: 'Транскрипт',
  resume: 'Резюме',
  onboarding: 'Онбординг',
  other: 'Другое',
}

export interface MentorAssignment {
  id: string
  mentor_id: string
  mentor_name?: string
  role: string
  is_active?: boolean
  assignment_status?: 'required' | 'awaiting_signature' | 'assigned' | 'active' | 'paused' | 'replaced' | 'completed' | string
  country_scope?: string | null
  functional_zone?: string | null
  first_task_due_date?: string | null
  assigned_at: string
}

export type CommSource = 'telegram' | 'whatsapp' | 'zoom' | 'manual'
export type MessageType = 'text_event' | 'attachment' | 'call_transcript' | 'general_chat'
export type StudentNoteStatus = 'draft' | 'approved' | 'rejected'
export type NoteSessionStatus = 'draft' | 'active' | 'completed' | 'cancelled' | 'interrupted' | 'failed'
export type NoteSessionLanguage = 'ru' | 'kk' | 'en'
export type NoteSessionCaptureMode = 'browser' | 'bot' | 'upload'

export interface CommunicationLog {
  id: string
  student_id: string
  source: CommSource
  message_type: MessageType
  raw_text?: string
  ai_summary?: string
  zoom_call_date?: string
  zoom_duration_min?: number
  created_at: string
}

export interface StudentNote {
  id: string
  student_id?: string | null
  student_name?: string | null
  title: string
  source_text: string
  summary_markdown: string
  student_summary_markdown?: string | null
  profile_snapshot: Record<string, unknown>
  suggested_changes: Record<string, unknown>
  applied_changes: Record<string, unknown>
  status: StudentNoteStatus
  created_by?: string | null
  reviewed_by?: string | null
  created_at: string
  reviewed_at?: string | null
  published_to_student?: boolean
  published_at?: string | null
  student_title?: string | null
  hidden_blocks?: string[]
  blocks?: { key: string; heading: string }[]
  is_important?: boolean
  source_kind?: 'manual' | 'meeting' | 'telegram'
  /** Как получена запись встречи (только в GET /notes/{id}). */
  recording?: NoteRecordingInfo | null
}

export interface NoteRecordingInfo {
  session_id: string
  capture_mode: NoteSessionCaptureMode
  quality?: 'ok' | 'incomplete' | 'empty' | null
  quality_reasons: string[]
  quality_warnings: string[]
  quality_reason_messages: string[]
  quality_warning_messages: string[]
  has_audio: boolean
  bot_status_reason?: string | null
}

export interface NoteTranscript {
  id: string
  session_id: string
  text: string
  timestamp: string
  speaker?: string | null
  client_segment_id?: string | null
  sequence_no: number
  created_at: string
}

export interface NoteSession {
  id: string
  student_id?: string | null
  student_name?: string | null
  note_id?: string | null
  meeting_id?: string | null
  title: string
  source: string
  status: NoteSessionStatus
  language: NoteSessionLanguage
  capture_mode: NoteSessionCaptureMode
  started_at: string
  ended_at?: string | null
  last_heartbeat_at?: string | null
  created_by?: string | null
  transcript_count: number
  latest_transcript?: string | null
  // Запись ботом
  meeting_url?: string | null
  bot_status?: MeetingBotStatus | null
  bot_status_reason?: string | null
  /** Готовый текст причины для ментора (с бэкенда, тот же, что в уведомлениях). */
  bot_status_message?: string | null
  bot_joined_at?: string | null
  has_audio?: boolean
  // Проверка качества перед конспектом
  quality?: 'ok' | 'incomplete' | 'empty' | null
  quality_reasons?: string[]
  quality_warnings?: string[]
}

export type MeetingBotStatus =
  | 'downloading'
  | 'transcribing'
  | 'joining'
  | 'waiting_room'
  | 'waiting_permission'
  | 'recording'
  | 'paused'
  | 'processing'
  | 'done'
  | 'failed'

export interface NoteSessionDetail extends NoteSession {
  transcripts: NoteTranscript[]
  backup_transcript_text?: string | null
  note?: StudentNote | null
}

export type NoteAudioChunkStatus = 'pending' | 'processing' | 'transcribed' | 'failed'

export interface NoteSessionAudioChunk {
  id: string
  session_id: string
  chunk_index: number
  file_size: number
  status: NoteAudioChunkStatus
  transcript_text?: string | null
  download_url?: string | null
  created_at: string
}

export interface NoteSessionReconcileResult {
  backup_transcript_text: string
  chunks: NoteSessionAudioChunk[]
  queued: boolean
}

export interface NoteSessionDraft {
  title: string
  source_text: string
  summary_markdown: string
  student_summary_markdown: string
  profile_snapshot: Record<string, unknown>
  suggested_changes: Record<string, unknown>
  change_preview: Array<{
    field: string
    old_value: unknown
    new_value: unknown
  }>
  /** "provider_chain" = real AI model, "heuristic" = rule-based fallback. */
  ai_model?: string | null
}

export interface ConfidentialNote {
  id: string
  note_text: string
  visible_to_role: NoteVisibility
  visible_to_student?: boolean
  created_by?: string
  created_at: string
}

export interface PendingInsight {
  id: string
  student_id: string
  insight_type: string
  proposed_changes: Record<string, unknown>
  unmatched_fields: Record<string, unknown>
  confidence: number
  risk_level: 'low' | 'sensitive'
  status: 'pending' | 'approved' | 'rejected'
  reviewed_by?: string
  auto_applied: boolean
  created_at: string
  reviewed_at?: string
}

export interface InsightWithDiff extends PendingInsight {
  diff: { field: string; old_value: unknown; new_value: unknown }[]
  student_name?: string
  is_mine?: boolean
  responsibles?: ResponsibleUser[]
  /** Начало сообщения, из которого ИИ взял предложение (есть только в общей очереди). */
  source_excerpt?: string | null
  source_sender?: string | null
  source_created_at?: string | null
  /** Исходное сообщение Telegram — для ссылки «Открыть в чате». */
  source_message_id?: string | null
  source_chat_id?: string | null
}

export type TelegramChatStatus = 'unbound' | 'active' | 'paused' | 'closed'

export interface TelegramChat {
  id: string
  chat_id: number
  chat_type: 'private' | 'group' | 'supergroup'
  title: string | null
  onboarding_message_id: number | null
  onboarding_text: string | null
  onboarding_updated_at: string | null
  status: TelegramChatStatus
  privacy_mode_disabled: boolean
  created_at: string
  session_id: string | null
  student_id: string | null
  student_name: string | null
  student_telegram_user_id: string | null
  student_telegram_username: string | null
  student_telegram_linked_at: string | null
  last_message_preview: string | null
  last_message_at: string | null
  pending_insight_count: number
  unresolved_attachment_count: number
  context_signal_count: number
  has_context_signal: boolean
  is_mine?: boolean
  responsible_count?: number
  responsibles?: ResponsibleUser[]
}

export interface TelegramAttachment {
  id: string
  file_name: string | null
  mime_type: string | null
  file_size: number | null
  status: 'pending' | 'downloaded' | 'parsed' | 'failed'
  can_download: boolean
}

export interface TelegramMessage {
  id: string
  telegram_message_id: number
  sender_tg_id: number | null
  sender_name: string | null
  sender_display_name?: string | null
  sender_role?: string
  is_current_user?: boolean
  message_type: 'text' | 'photo' | 'document' | 'voice' | 'video_note' | 'other'
  raw_text: string | null
  created_at: string
  attachments: TelegramAttachment[]
}

export interface TelegramParticipant {
  telegram_user_id: number
  sender_name: string | null
  display_name: string | null
  role: string
  is_current_user: boolean
}

export interface TelegramChatSessionHistory {
  id: string
  chat_id: string
  student_id: string | null
  student_name: string | null
  status: 'active' | 'closed'
  opened_by: string | null
  opened_by_name: string | null
  opened_at: string
  closed_at: string | null
}

export interface TelegramPairingCode {
  code: string
  deep_link: string
  expires_at: string
}

export interface TelegramGroupSetupLink {
  code: string
  startgroup_link: string
  suggested_title: string
  expires_at: string
}

export interface TelegramPairingCandidate {
  code: string
  status: 'waiting' | 'detected' | 'confirmed' | 'cancelled' | 'expired'
  student_id: string
  student_name: string | null
  expires_at: string
  detected_at: string | null
  candidate: {
    id: string
    telegram_chat_id: number
    title: string | null
    chat_type: 'private' | 'group' | 'supergroup'
  } | null
}

export interface TelegramGroupReadiness {
  chat_id: string
  telegram_chat_id: number
  title: string | null
  bot_in_chat: boolean
  bot_is_admin: boolean
  can_change_info: boolean
  can_invite_users: boolean
  privacy_mode_disabled: boolean
  ready: boolean
  issues: string[]
  telegram_error: string | null
  checked_at: string
}

export interface TelegramGroupInviteLink {
  id: string
  invite_link: string
  expires_at: string
  expected_student_id: string
  expected_student_name: string
}

export type TelegramChatInsight = InsightWithDiff

export interface TelegramContextProfileUpdate {
  field: string
  value: unknown
  old_value?: unknown
  reason?: string
}

export interface TelegramContextDraft {
  draft_run_id?: string
  summary: string
  source_text: string
  student_id: string
  student_name: string
  profile_snapshot: Record<string, unknown>
  source_last_message_id?: string
  prompt_version?: string
  model?: string | null
  source_filter?: { q?: string; limit?: number }
  profile_updates: TelegramContextProfileUpdate[]
  profile_notes: string[]
  follow_ups: string[]
  document_flags: string[]
  contradictions: string[]
  quality_warnings: string[]
  ignored_as_noise: string[]
}

export interface TelegramContextApplyResult {
  note_id: string
  applied_changes: Array<{ field: string; old_value: unknown; new_value: unknown }>
  profile_notes_saved: number
}

// Unlike TelegramContextApplyResult, the combined workspace flow doesn't create
// one ConfidentialNote per item — profile_notes/document_flags/contradictions/
// quality_warnings are folded into a single StudentNote, and follow_ups become
// StudentTask rows instead (counted here, not saved as notes).
export interface WorkspaceContextApplyResult {
  note_id: string
  applied_changes: Array<{ field: string; old_value: unknown; new_value: unknown }>
  tasks_created: number
}

export interface TelegramImportResult {
  chat_id: string
  mode?: 'desktop_json' | 'client_session'
  source?: string
  status?: 'completed' | 'failed' | 'pending'
  imported: number
  skipped: number
  total: number
}

export interface TelegramImportCapabilities {
  chat_id: string
  active_mode: 'desktop_json' | 'client_session'
  modes: Array<{
    mode: 'desktop_json' | 'client_session'
    enabled: boolean
    label: string
    description: string
  }>
}

export function hasReviewPending(chat: TelegramChat): boolean {
  return (chat.status === 'active' || chat.status === 'paused') && chat.pending_insight_count > 0
}

export const TELEGRAM_STATUS_LABELS: Record<TelegramChatStatus, string> = {
  unbound: 'Не привязан',
  active: 'Активен',
  paused: 'На паузе',
  closed: 'Завершён',
}

export const TELEGRAM_STATUS_COLORS: Record<TelegramChatStatus, string> = {
  unbound: 'bg-slate-50 text-slate-600 border border-slate-200',
  active: 'bg-emerald-50 text-emerald-700 border border-emerald-200',
  paused: 'bg-amber-50 text-amber-700 border border-amber-200',
  closed: 'bg-gray-50 text-gray-500 border border-gray-200',
}

export const TELEGRAM_FIELD_LABELS_RU: Record<string, string> = {
  full_name: 'ФИО',
  phone: 'Телефон',
  city: 'Город',
  age: 'Возраст',
  degree_level: 'Ступень',
  specialty: 'Специальность',
  group_direction: 'Направление',
  additional_sphere: 'Доп. сфера',
  gpa: 'GPA',
  achievements_text: 'Достижения',
  budget_per_year: 'Бюджет в год',
  transcript_resume_url: 'Транскрипт/резюме',
  intake_year: 'Год поступления',
  intake_season: 'Сезон поступления',
}

export interface StudentFull extends StudentListItem {
  notion_sync?: { state: string; queued: number; conflicts: number; dry_run?: boolean }
  is_archived: boolean
  user_id?: string | null  // linked portal (student) account, if access was granted
  specialty?: string
  age?: number | null
  group_direction?: string | null
  additional_sphere?: string | null
  gpa?: string
  achievements_text?: string
  budget_per_year?: string
  transcript_resume_url?: string | null
  intake_season?: 'fall' | 'spring' | 'summer' | null
  work_folder_url?: string | null
  work_phone?: string | null
  contracts: Contract[]
  applications: Application[]
  services: Service[]
  portfolio_progress?: PortfolioProgress
  documents: Document[]
  student_tasks: StudentTask[]
  mentor_assignments: MentorAssignment[]
  communication_logs: CommunicationLog[]
  notes: StudentNote[]
  pending_insights: PendingInsight[]
  guardians?: Guardian[]
  confidential_notes?: ConfidentialNote[]
  responsibles?: ResponsibleUser[]
  team_readiness?: TeamReadiness
  is_mine?: boolean
  alerts?: StudentAlert[]
}

export interface StudentAlert {
  level: 'danger' | 'warning' | 'info'
  kind: 'payment_due' | 'payment_overdue' | 'payment_after_offer' | 'payment_offer_received' | 'mentor_unpaid'
  title: string
  amount: number | null
  currency: string
  due_date: string | null
  days: number | null
}

export interface Country {
  id: string
  country_name: string
  vpp_required: boolean
  submission_deadline_notes?: string
  notes?: string
  code?: string
  flag_emoji?: string
  flag_url?: string
  degree_levels: Array<'undergraduate' | 'graduate'>
}

export interface FinanceSummaryByCurrency {
  currency: string
  total_contracts: number
  total_amount: string
  total_paid: string
  total_remaining: string
  remaining_known_count: number
}

export interface FinanceSummary {
  total_contracts: number
  total_amount: string
  total_paid: string
  total_remaining: string
  remaining_known_count: number
  currency?: string
  by_currency?: FinanceSummaryByCurrency[]
}

export interface FinanceBreakdownContract {
  contract_id: string
  student_id: string
  student_name: string
  intake_year: number
  degree_level: DegreeLevel
  pipeline_status?: PipelineStatus
  currency: string
  amount?: string | null
  paid_amount: string
  remaining_amount: string
  calculated_remaining_amount: string
  manager_name?: string | null
  mentor_name?: string | null
  responsible_name?: string | null
  responsible_role?: 'manager' | 'mentor' | null
}

export interface FinanceBreakdown {
  contracts: FinanceBreakdownContract[]
}

export interface MentorPayout {
  mentor_id: string
  mentor_name: string
  paid: string
  to_be_paid: string
  currency?: string
}

export interface ClientBalance {
  student_id: string
  full_name: string
  intake_year: number
  degree_level: DegreeLevel
  pipeline_status?: PipelineStatus
  remaining: string
  currency: string
  responsible_name?: string | null
  responsible_role?: 'manager' | 'mentor' | null
}

export interface PaginatedResponse<T> {
  total_all?: number
  items: T[]
  total: number
  page: number
  size: number
  pages: number
}

export interface HistoryEntry {
  id: string
  entity_type: string
  entity_id: string
  field_changed: string
  old_value?: string | null
  new_value?: string | null
  changed_by?: string | null
  source?: string | null
  changed_at: string
}

/**
 * Этапы воронки: подпись и порядок сразу. Порядок ключей здесь — это порядок
 * колонок на доске и пунктов в выпадающих списках, поэтому новый этап
 * достаточно вписать сюда один раз, в нужное место.
 *
 * `Record<PipelineStatus, string>` заставляет компилятор ругаться, если этап
 * добавили в тип, но забыли здесь. Раньше рядом жил ещё и отдельный массив
 * колонок — его никто не сверял, и статус, не попавший в него руками, просто
 * не появлялся на доске.
 */
export const PIPELINE_STATUS_LABELS: Record<PipelineStatus, string> = {
  // Порядок — как у опций «Статус выплат» в Notion: менеджеры сверяют одно
  // с другим, и в фильтре и на доске статусы стоят там же, где они привыкли.
  completed_admitted: 'Работа окончена — Поступил',
  changed_mind: 'Работа окончена — Передумал',
  lost_applicant: 'Пропал абитуриент',
  unpaid: 'Не оплачено',
  refund: 'На возврате',
  paused: 'Пауза',
  active_work: 'Активная работа',
  on_visa: 'На визе',
  problem: 'Проблема',
  suspended: 'Подвешено',
  ielts_retake: 'Пересдача IELTS',
  reapplication: 'Переподача',
  transferred_pipeline: 'Перевели на другой продукт',
  no_status: 'Нет статуса',
}

// Цвета как у опций «Статус выплат» в Notion — менеджеры привыкли к ним там.
// Сама палитра (обе темы, контраст под тестом) — в lib/notionColors.ts.
const NOTION_TAG = {
  default: notionTagClass('default'),
  gray: notionTagClass('gray'),
  orange: notionTagClass('orange'),
  yellow: notionTagClass('yellow'),
  green: notionTagClass('green'),
  blue: notionTagClass('blue'),
  purple: notionTagClass('purple'),
  red: notionTagClass('red'),
}

export const PIPELINE_STATUS_COLORS: Record<PipelineStatus, string> = {
  completed_admitted: NOTION_TAG.green,
  changed_mind: NOTION_TAG.gray,
  lost_applicant: NOTION_TAG.gray,
  unpaid: NOTION_TAG.default,
  refund: NOTION_TAG.red,
  paused: NOTION_TAG.purple,
  active_work: NOTION_TAG.green,
  on_visa: NOTION_TAG.orange,
  problem: NOTION_TAG.red,
  suspended: NOTION_TAG.red,
  ielts_retake: NOTION_TAG.blue,
  reapplication: NOTION_TAG.blue,
  transferred_pipeline: NOTION_TAG.yellow,
  no_status: NOTION_TAG.default,
}

export const DEGREE_LEVEL_LABELS: Record<DegreeLevel, string> = {
  undergraduate: 'Бакалавр',
  masters: 'Магистр',
  foundation: 'Foundation',
  found_ug: 'Found+UG',
}

export const DEGREE_LEVEL_COLORS: Record<DegreeLevel, string> = {
  undergraduate: 'bg-sky-50 text-sky-700 border border-sky-200',
  masters: 'bg-violet-50 text-violet-700 border border-violet-200',
  foundation: 'bg-emerald-50 text-emerald-700 border border-emerald-200',
  found_ug: 'bg-teal-50 text-teal-700 border border-teal-200',
}

export const SERVICE_TYPE_LABELS: Record<ServiceType, string> = {
  proforientation: 'Профориентация',
  ielts_mock: 'IELTS Mock',
  ielts_prep: 'Подготовка IELTS',
  sat_prep: 'Подготовка SAT',
  portfolio_improvement: 'Портфолио UP',
  english_general: 'Общий английский',
}

export const SERVICE_STATUS_LABELS: Record<ServiceStatus, string> = {
  not_started: 'Не начато',
  scheduled: 'Запланировано',
  in_progress: 'В процессе',
  completed: 'Завершено',
  failed: 'Провалено',
  not_applicable: 'Н/П',
}

export const SUBMISSION_STATUS_LABELS: Record<SubmissionStatus, string> = {
  not_started: 'Не начато',
  documents_prep: 'Подготовка',
  submitted: 'Подано',
  offer_received: 'Оффер',
  rejected: 'Отказ',
  enrolled: 'Зачислен',
}

/** Статус визы раньше показывался сырым значением из БД («not_started»)
 *  во всех интерфейсах — читать это студенту невозможно. */
export const VISA_STATUS_LABELS: Record<string, string> = {
  not_started: 'Не начата',
  applied: 'Подана',
  received: 'Получена',
  refused: 'Отказ',
}

export const ROLE_LABELS: Record<UserRole, string> = {
  admin: 'Администратор',
  mzk_manager: 'МЗК',
  academic_head: 'Академический руководитель',
  finance_manager: 'Финансист',
  mentor: 'Ментор',
  student: 'Студент',
}

/**
 * Колонки доски — выводятся из справочника этапов, а не выписываются вторым
 * списком. Ручной список был единственным местом, которое ничто не сверяло:
 * тип и обе таблицы подписей связаны через `Record<PipelineStatus, …>` и
 * расходиться не могут, а массив мог — и тогда этап терял колонку молча.
 */
export const PIPELINE_COLUMNS = Object.keys(PIPELINE_STATUS_LABELS) as PipelineStatus[]
