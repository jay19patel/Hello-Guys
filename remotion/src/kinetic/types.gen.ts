// Generated from backend/creative_studio/kinetic/schema.py (python -c 'from creative_studio.kinetic import codegen; codegen.write()'). Do not edit.
export type AvatarBadge = {
  start: number;
  end: number | null;
  type: "avatar_badge";
  props: AvatarBadgeProps;
};

export type AvatarBadgeProps = {
  x: number;
  y: number;
};

export type Background = {
  kind: "color" | "split" | "diagonal" | "image" | "paper";
  color: string;
  panel: string | null;
  image: string | null;
};

export type Brand = {
  handle: string;
  avatar: string | null;
  character: string | null;
  palette: Record<string, string>;
  fonts: Fonts;
};

export type ButtonState = {
  start: number;
  end: number | null;
  type: "button_state";
  props: ButtonStateProps;
};

export type ButtonStateProps = {
  variant: "follow" | "approve" | "reject";
  tap_at: number | null;
};

export type Card = {
  start: number;
  end: number | null;
  type: "card";
  props: CardProps;
};

export type CardProps = {
  words: Word[];
  color: string;
  enter: "bottom" | "left" | "right";
};

export type Character = {
  start: number;
  end: number | null;
  type: "character";
  props: CharacterProps;
};

export type CharacterProps = {
  side: "right" | "left";
  who: string | null;
  expression: string | null;
  image: string | null;
  talk_image: string | null;
  talk: number[][];
  enter: boolean;
};

export type Chart = {
  start: number;
  end: number | null;
  type: "chart";
  props: ChartProps;
};

export type ChartProps = {
  kind: "bar" | "line" | "number";
  items: Item[];
  title: string;
  unit: string;
  prefix: string;
};

export type CommentBubbles = {
  start: number;
  end: number | null;
  type: "comment_bubbles";
  props: CommentBubblesProps;
};

export type CommentBubblesProps = {
  items: Item[];
};

export type Compare = {
  start: number;
  end: number | null;
  type: "compare";
  props: CompareProps;
};

export type CompareProps = {
  left: string;
  right: string;
  left_items: Item[];
  right_items: Item[];
};

export type DmCard = {
  start: number;
  end: number | null;
  type: "dm_card";
  props: DmCardProps;
};

export type DmCardProps = {
  text: string;
  chips: string[];
};

export type DraftCards = {
  start: number;
  end: number | null;
  type: "draft_cards";
  props: DraftCardsProps;
};

export type DraftCardsProps = {
  count: number;
  approved_at: number | null;
};

export type Events = {
  start: number;
  end: number | null;
  type: "events";
  props: EventsProps;
};

export type EventsProps = {
  items: Item[];
};

export type Fonts = {
  sans: string;
  serif: string;
  display: string;
};

export type Item = {
  label: string;
  at: number | null;
  icon: string | null;
  sub: string | null;
  depth: number;
  highlight_at: number | null;
  color: string | null;
  value: number | null;
};

export type ListReveal = {
  start: number;
  end: number | null;
  type: "list_reveal";
  props: ListRevealProps;
};

export type ListRevealProps = {
  items: Item[];
};

export type Outro = {
  start: number;
  end: number | null;
  type: "outro";
  props: OutroProps;
};

export type OutroProps = {
  next_label: string;
  logo_at: number | null;
};

export type Quote = {
  start: number;
  end: number | null;
  type: "quote";
  props: QuoteProps;
};

export type QuoteProps = {
  items: Item[];
  source: string;
};

export type Scene = {
  id: string;
  start: number;
  end: number;
  background: Background;
  bg_word: string | null;
  deco_text: string | null;
  transition_in: "cut" | "diagonal_wipe" | "split_slide" | "crossfade";
  layout: "left_text" | "center_bracket" | "text_plus_window" | "text_plus_character" | "split_panel" | "outro";
  watermark_pos: "top_right" | "mid_left" | "none";
  elements: (TextLine | Card | TagPill | Sticker | UiWindow | ListReveal | Typing | CommentBubbles | ButtonState | TimelineCut | Storyboard | DraftCards | DmCard | Swatches | Character | AvatarBadge | Outro | Quote | Chart | Events | Compare | Source)[];
};

export type Source = {
  start: number;
  end: number | null;
  type: "source";
  props: SourceProps;
};

export type SourceProps = {
  text: string;
  label: string;
};

export type Sticker = {
  start: number;
  end: number | null;
  type: "sticker";
  props: StickerProps;
};

export type StickerProps = {
  name: string;
  x: number;
  y: number;
  size: number;
  rotate: number;
  cross: boolean;
};

export type Storyboard = {
  start: number;
  end: number | null;
  type: "storyboard";
  props: StoryboardProps;
};

export type StoryboardProps = {
  items: Item[];
};

export type Swatches = {
  start: number;
  end: number | null;
  type: "swatches";
  props: SwatchesProps;
};

export type SwatchesProps = {
  colors: string[];
  shape: "dots" | "dashes";
};

export type TagPill = {
  start: number;
  end: number | null;
  type: "tag_pill";
  props: TagPillProps;
};

export type TagPillProps = {
  label: string;
  color: string;
  text_color: string;
};

export type TextLine = {
  start: number;
  end: number | null;
  type: "text_line";
  props: TextLineProps;
};

export type TextLineProps = {
  role: "lead" | "hero" | "sub" | "caption";
  words: Word[];
  color: string | null;
};

export type TimelineCut = {
  start: number;
  end: number | null;
  type: "timeline_cut";
  props: TimelineCutProps;
};

export type TimelineCutProps = {
  blocks: number;
  cuts: number[];
  cut_at: number | null;
};

export type Typing = {
  start: number;
  end: number | null;
  type: "typing";
  props: TypingProps;
};

export type TypingProps = {
  text: string;
  placeholder: string;
  paste: boolean;
  heart: boolean;
};

export type UiWindow = {
  start: number;
  end: number | null;
  type: "ui_window";
  props: UiWindowProps;
};

export type UiWindowProps = {
  kind: "app" | "finder" | "chat" | "tools" | "note" | "tree" | "drop";
  title: string;
  items: Item[];
  text: string;
  text_at: number | null;
  paste: boolean;
  image: string | null;
};

export type VideoInfo = {
  width: number;
  height: number;
  fps: number;
  duration_frames: number;
  brand: Brand;
  style: "kinetic" | "editorial";
  captions: boolean;
};

export type Word = {
  text: string;
  start: number;
  end: number;
  style: "normal" | "bold" | "accent" | "highlight" | "strike" | "serif";
  color: string | null;
};

export type Timeline = {
  video: VideoInfo;
  scenes: Scene[];
};

export type ElementType = "avatar_badge" | "button_state" | "card" | "character" | "chart" | "comment_bubbles" | "compare" | "dm_card" | "draft_cards" | "events" | "list_reveal" | "outro" | "quote" | "source" | "sticker" | "storyboard" | "swatches" | "tag_pill" | "text_line" | "timeline_cut" | "typing" | "ui_window";
