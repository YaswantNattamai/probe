export interface User {
  id: string
  email: string
}

export interface Project {
  name: string
  description: string
  tech_stack: string[]
  role: string
  claimed_impact: string[]
}

export interface Experience {
  organization: string
  role: string
  start: string
  end: string
  highlights: string[]
}

export interface Education {
  institution: string
  degree: string
  field_of_study: string
  start: string
  end: string
  grade: string
}

export interface CandidateProfile {
  name: string
  summary: string
  education: Education[]
  skills: string[]
  projects: Project[]
  experience: Experience[]
  achievements: string[]
}

export interface ProfileOut {
  id: string
  version: number
  origin: 'parsed' | 'edited'
  profile: CandidateProfile
  updated_at: string
}

export interface ResumeOut {
  id: string
  original_filename: string
  status: 'pending' | 'processing' | 'done' | 'failed'
  error: string | null
}

export interface SessionOut {
  id: string
  interview_type: string
  difficulty: string
  persona: string
  duration_s: number
  status: string
  created_at: string
  started_at: string | null
  ended_at: string | null
  subjects?: string[]
  report_id?: string | null
  report_status?: 'pending' | 'processing' | 'done' | 'failed' | null
}

export interface SessionDetail extends SessionOut {
  topics: { title: string; kind: string }[]
  turns: { idx: number; speaker: string; text: string; interrupted: boolean }[]
}

export interface Page<T> {
  items: T[]
  total: number
  limit: number
  offset: number
}

export const INTERVIEW_TYPES: Record<string, string> = {
  project_deep_dive: 'Project deep-dive',
  behavioural: 'Behavioural / HR',
  cs_fundamentals: 'CS fundamentals',
  mixed: 'Mixed (campus technical round)',
}

export const DIMENSIONS = ['clarity', 'depth', 'ownership', 'impact', 'structure'] as const
export type Dimension = (typeof DIMENSIONS)[number]

export interface ScoredDimension {
  score: number | null
  evidence: string[]
  justification: string
  applicable?: boolean // false: doesn't apply to this kind of topic (e.g. impact for a concept question)
}

export interface TopicReport {
  topic_index: number
  title: string
  kind: string
  scores: Record<Dimension, ScoredDimension>
}

export interface AnswerMetrics {
  turn_idx: number
  words: number
  fillers: number
  filler_rate: number
  wpm: number | null
  long_pauses: number | null
  rambling: boolean
}

export interface DeliveryMetrics {
  answers: AnswerMetrics[]
  answer_count: number
  avg_answer_words: number
  longest_answer_turn: number | null
  longest_answer_words: number
  filler_rate: number
  top_fillers: [string, number][]
  talk_ratio: number
  avg_wpm: number | null
  long_pauses: number | null
}

export interface SayItBetterItem {
  turn_idx: number
  question: string
  original: string
  missing: string[]
  improved_answer: string | null
  unsupported_claims: string[]
}

export interface ReportOut {
  id: string
  session_id: string
  status: 'pending' | 'processing' | 'done' | 'failed'
  error: string | null
  scores: {
    rubric_version: number
    topics: TopicReport[]
    overall: Record<Dimension, number | null>
    overall_score: number | null
  } | null
  metrics: DeliveryMetrics | null
  say_it_better: SayItBetterItem[] | null
  shared: boolean
  useful: boolean | null
}

export interface HistoryOut {
  points: {
    session_id: string
    report_id: string
    date: string
    interview_type: string
    overall: Record<Dimension, number | null>
    overall_score: number | null
  }[]
  weakest: { dimension: Dimension; average: number; advice: string } | null
  most_missed_target: string | null
}

export const SUBJECTS: Record<string, string> = {
  dbms: 'DBMS',
  os: 'Operating systems',
  networks: 'Computer networks',
  dsa: 'Data structures & algorithms',
  oop: 'Object-oriented programming',
}

export interface PracticeAssessment {
  classification: string
  covered: string[]
  missing: string[]
  evidence: string[]
}

export interface PracticeOut {
  id: string
  turn_idx: number
  answer: string
  created_at: string
  before: PracticeAssessment
  after: PracticeAssessment
  newly_covered: string[]
  still_missing: string[]
  verdict: 'better' | 'same' | 'worse'
  feedback: string
}

export interface RoomOut {
  id: string
  title: string
  host_name: string
  status: 'active' | 'ended'
  invite_token: string
  created_at: string
  ended_at: string | null
}

export interface RoomToken {
  room_id: string
  token: string
  expires_in: number
  role: 'host' | 'guest'
  name: string
  title: string
}

export interface InviteOut {
  title: string
  host_name: string
  status: 'active' | 'ended'
}
