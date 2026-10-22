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
