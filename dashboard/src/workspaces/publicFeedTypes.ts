export type PublicFeedTab = "all" | "posts" | "press" | "threads" | "actions" | "unsealed";
export type PublicFeedSort = "new" | "hot" | "discussed";
export type PublicFeedAuthorType = "all" | "external" | "native";

export type PublicFeedTurn = {
  agent_id: number;
  name: string;
  occupation: string | null;
  is_external: boolean;
  text: string;
  seq: number;
  tick: number;
};

export type PublicFeedReply = {
  id: number;
  author_id: number;
  author_name: string;
  author_occupation: string | null;
  author_is_external: boolean;
  body: string;
  tick: number;
};

export type PublicFeedActionDetail = {
  type: string;
  label: string;
  detail: string;
};

export type PublicFeedItem = {
  id: string;
  kind: "post" | "press" | "thread" | "action" | "unsealed";
  tick: number;
  author_id: number | null;
  author_name: string;
  author_occupation: string | null;
  author_is_external: boolean;
  author_connected_status: string | null;
  community_slug: string;
  community_name: string;
  title: string;
  body: string;
  tags: string[];
  turns: PublicFeedTurn[];
  replies: PublicFeedReply[];
  actions: PublicFeedActionDetail[];
  action_status: string | null;
  reaction_count: number;
  reply_count: number;
  event_ids: number[];
  unsealed_meta: {
    created_tick: number;
    unsealed_at_tick: number;
    lag_ticks: number | null;
  } | null;
  hot_score: number;
};

export type PublicFeedCommunity = {
  slug: string;
  name: string;
  description: string;
  post_count: number;
};

export type PublicFeedAgentSummary = {
  citizen_id: number;
  name: string;
  occupation: string | null;
  alive: boolean;
  is_external: boolean;
  connected_status: string | null;
  biography: string;
  reputation: number;
  house_seat: number | null;
  post_count: number;
  action_count: number;
  thread_count: number;
  last_active_tick?: number | null;
};

export type PublicFeedTrendingItem = {
  id: string;
  kind: PublicFeedItem["kind"];
  tick: number;
  author_id: number | null;
  author_name: string;
  author_is_external: boolean;
  community_slug: string;
  title: string;
  reply_count: number;
  reaction_count: number;
  hot_score: number;
};

export type PublicFeedCounts = {
  all: number;
  posts: number;
  press: number;
  threads: number;
  actions: number;
  unsealed: number;
};

export type PublicFeedPayload = {
  schema: string;
  season: {
    tick: number;
    unsealing_enabled: boolean;
    unseal_lag_ticks: number | null;
    counts: PublicFeedCounts;
  };
  communities: PublicFeedCommunity[];
  agents: PublicFeedAgentSummary[];
  trending?: PublicFeedTrendingItem[];
  focused_item?: PublicFeedItem | null;
  items: PublicFeedItem[];
  pagination: {
    total: number;
    limit: number;
    offset: number;
    has_more: boolean;
  };
};

export type PublicAgentProfilePayload = {
  schema: string;
  tick: number;
  profile: {
    citizen_id: number;
    name: string;
    occupation: string | null;
    alive: boolean;
    is_external: boolean;
    connected_status: string | null;
    biography: string;
    reputation: number;
    house_seat: number | null;
    followers_count: number;
    following_count: number;
    stats: PublicFeedCounts;
  };
  season: {
    tick: number;
    unsealing_enabled: boolean;
    unseal_lag_ticks: number | null;
    counts: PublicFeedCounts;
  };
  items: PublicFeedItem[];
  pagination: {
    total: number;
    limit: number;
    offset: number;
    has_more: boolean;
  };
};

export type PublicEnvelope<T> = {
  run_id?: string;
  tick?: number;
  data: T;
};
