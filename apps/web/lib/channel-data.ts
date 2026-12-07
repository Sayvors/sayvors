export interface Channel {
  slug: string;
  name: string;
  icon: string;
  color: string;
  connected: boolean;
  agentActive: boolean;
  scopes: string[];
}

export interface Conversation {
  id: string;
  name: string;
  avatar: string;
  lastMsg: string;
  time: string;
  unread: boolean;
  agentMode: boolean;
}

export interface Message {
  /** Mock rows use a number; real inbox rows use their UUID. */
  id: number | string;
  role: "user" | "agent";
  content: string;
  time: string;
}


export const channels: Channel[] = [
  {
    slug: "instagram",
    name: "Instagram",
    icon: "📸",
    color: "from-pink-500 to-purple-500",
    connected: true,
    agentActive: false,
    scopes: ["instagram_basic", "instagram_manage_messages", "pages_show_list"],
  },
  {
    slug: "x",
    name: "X / Twitter",
    icon: "🐦",
    color: "from-sky-400 to-blue-500",
    connected: true,
    agentActive: false,
    scopes: ["tweet.read", "users.read", "dm.read", "dm.write"],
  },
  {
    slug: "facebook",
    name: "Facebook",
    icon: "👤",
    color: "from-blue-500 to-blue-600",
    connected: false,
    agentActive: false,
    scopes: ["pages_manage_metadata", "pages_messaging", "pages_show_list"],
  },
  {
    slug: "telegram",
    name: "Telegram",
    icon: "✈️",
    color: "from-blue-400 to-indigo-500",
    connected: true,
    agentActive: true,
    scopes: ["bot_token"],
  },
  {
    slug: "whatsapp",
    name: "WhatsApp",
    icon: "💬",
    color: "from-green-400 to-emerald-500",
    connected: true,
    agentActive: false,
    scopes: ["whatsapp_business_messaging", "whatsapp_business_management"],
  },
  {
    slug: "linkedin",
    name: "LinkedIn",
    icon: "💼",
    color: "from-blue-600 to-blue-700",
    connected: false,
    agentActive: false,
    scopes: ["r_liteprofile", "r_emailaddress", "w_member_social"],
  },
  {
    slug: "tiktok",
    name: "TikTok",
    icon: "🎵",
    color: "from-black to-gray-900",
    connected: false,
    agentActive: false,
    scopes: ["user.info.basic", "video.list", "video.publish"],
  },
];
