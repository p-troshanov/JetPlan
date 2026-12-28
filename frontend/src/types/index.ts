// frontend/src/types/index.ts
// Описывает общие frontend-типы профиля, проектов и задач.
export interface Category {
  members?: string[]; guest?: boolean; shared?: boolean;
  id: string;
  user_id: string;
  name: string;
  subcategory?: string;
  category_type: string;
  revision?: number;
  notification_chat_id?: string | null;
  notification_thread_id?: string | null;
  notification_topic_name?: string | null;
  notification_error?: string | null;
}

export interface Task {
  start_date?: string | null
  parent_task_id?: string | null
  subtasks?: Task[]
  shared?: boolean; guest?: boolean;
  has_images?: boolean
  id: string;
  user_id: string;
  description: string;
  due_date?: string | null;
  revision?: number;
  category_id?: string | null;
  due_at?: string | null;
  priority: 'low' | 'medium' | 'high' | string;
  status: 'pending' | 'completed' | 'cancelled' | string;
  order_index: number;
  created_at: string;
  category?: Category | null;
  reminder_enabled?: boolean;
  reminder_minutes?: number;
  recurrence_rule?: string;
}
