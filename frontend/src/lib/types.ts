export interface User {
  id: string;
  email: string;
  created_at: string;
}

export interface TokenResponse {
  access_token: string;
  token_type: string;
  user: User;
}

export type DocumentStatus = "pending" | "processing" | "ready" | "failed";

export interface DocumentItem {
  id: string;
  user_id: string;
  filename: string;
  status: DocumentStatus;
  error_message: string | null;
  page_count: number | null;
  created_at: string;
}

export interface SourceCitation {
  document_id: string;
  document_name: string;
  page_number: number;
  snippet: string;
  score: number;
}

export interface Message {
  id: string;
  conversation_id: string;
  role: "user" | "assistant";
  content: string;
  sources: SourceCitation[] | null;
  created_at: string;
}

export interface Conversation {
  id: string;
  user_id: string;
  title: string;
  created_at: string;
  messages?: Message[];
}
