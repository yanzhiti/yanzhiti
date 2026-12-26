/**
 * spark-icons.tsx
 * 自研图标别名层，替代 @agentscope-ai/icons 的 Spark* 图标。
 * 全部映射到 lucide-react 中语义最接近的图标，彻底移除对 @agentscope-ai/icons 的依赖。
 * 业务文件将 `from "@agentscope-ai/icons"` 改为 `from "@/components/ui/spark-icons"` 即可。
 */
import {
  Bot,
  Paperclip,
  Upload,
  BarChart3,
  Globe,
  IdCard,
  Languages,
  Database,
  Calendar,
  Bug,
  Trash2,
  ChevronDown,
  Pencil,
  Mail,
  Moon,
  FileText,
  History,
  Image as ImageIcon,
  Wifi,
  Lock,
  Unlock,
  Wand2,
  Bookmark,
  Tag,
  PanelLeftOpen,
  PanelLeftClose,
  Mic,
  Store,
  Edit3,
  Sun,
  PlusCircle,
  Plus,
  ScanLine,
  Search,
  UserSearch,
  Save,
  MoreHorizontal,
  MessageSquare,
  Maximize2,
  FileText as FilePdf,
  Video,
  Volume2,
  Users,
  Sparkles,
  File,
  Network,
  ArrowRight,
  Computer,
  ChevronUp,
  Copy,
  Wrench,
  X,
  Settings,
} from "lucide-react";

export const SparkAgentLine = Bot;
export const SparkAttachmentLine = Paperclip;
export const SparkAudiouploadLine = Upload;
export const SparkBarChartLine = BarChart3;
export const SparkBrowseLine = Globe;
export const SparkCardLine = IdCard;
export const SparkChatTabFill = MessageSquare;
export const SparkChinese = Languages;
export const SparkChinese02Line = Languages;
export const SparkEnglish = Languages;
export const SparkEnglish02Line = Languages;
export const SparkRusLine = Languages;
export const SparkComputerLine = Computer;
export const SparkCopyLine = Copy;
export const SparkDataLine = Database;
export const SparkDateLine = Calendar;
export const SparkDebugLine = Bug;
export const SparkDeleteLine = Trash2;
export const SparkDownLine = ChevronDown;
export const SparkEditLine = Pencil;
export const SparkEmailLine = Mail;
export const SparkExitFullscreenLine = Maximize2;
export const SparkFilePdfLine = FilePdf;
export const SparkHistoryLine = History;
export const SparkImageuploadLine = ImageIcon;
export const SparkTextImageLine = ImageIcon;
export const SparkInternetLine = Wifi;
export const SparkLocalFileLine = File;
export const SparkLockFill = Lock;
export const SparkLockLine = Unlock;
export const SparkMagicWandLine = Wand2;
export const SparkMarkFill = Bookmark;
export const SparkMarkLine = Tag;
export const SparkMcpMcpLine = Network;
export const SparkMenuExpandLine = PanelLeftOpen;
export const SparkMenuFoldLine = PanelLeftClose;
export const SparkMicLine = Mic;
export const SparkModePlazaLine = Store;
export const SparkModifyLine = Edit3;
export const SparkMoonLine = Moon;
export const SparkNewChatFill = PlusCircle;
export const SparkOperateRightLine = ArrowRight;
export const SparkOtherLine = MoreHorizontal;
export const SparkPlusLine = Plus;
export const SparkSaveLine = Save;
export const SparkScanLine = ScanLine;
export const SparkSearchLine = Search;
export const SparkSearchUserLine = UserSearch;
export const SparkSunLine = Sun;
export const SparkTextLine = FileText;
export const SparkToolLine = Wrench;
export const SparkUpLine = ChevronUp;
export const SparkUserGroupLine = Users;
export const SparkVideouploadLine = Video;
export const SparkVoiceChat = Volume2;
export const SparkVoiceChat01Line = Volume2;
export const SparkWifiLine = Wifi;
export const SparkCloseLine = X;
export const SparkSettingsLine = Settings;
export { Sparkles };
