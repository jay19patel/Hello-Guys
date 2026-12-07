// Generated from backend/creative_studio/kinetic/schema.py (python -c 'from creative_studio.kinetic import codegen; codegen.write()'). Do not edit.
import {z} from 'zod';

export const AvatarBadgePropsSchema = z.object({
  x: z.number(),
  y: z.number(),
});

export const AvatarBadgeSchema = z.object({
  start: z.number(),
  end: z.union([z.number(), z.null()]),
  type: z.literal("avatar_badge"),
  props: AvatarBadgePropsSchema,
});

export const BackgroundSchema = z.object({
  kind: z.enum(["color", "split", "diagonal", "image", "paper"]),
  color: z.string(),
  panel: z.union([z.string(), z.null()]),
  image: z.union([z.string(), z.null()]),
});

export const FontsSchema = z.object({
  sans: z.string(),
  serif: z.string(),
  display: z.string(),
});

export const BrandSchema = z.object({
  handle: z.string(),
  avatar: z.union([z.string(), z.null()]),
  character: z.union([z.string(), z.null()]),
  palette: z.record(z.string(), z.string()),
  fonts: FontsSchema,
});

export const ButtonStatePropsSchema = z.object({
  variant: z.enum(["follow", "approve", "reject"]),
  tap_at: z.union([z.number(), z.null()]),
});

export const ButtonStateSchema = z.object({
  start: z.number(),
  end: z.union([z.number(), z.null()]),
  type: z.literal("button_state"),
  props: ButtonStatePropsSchema,
});

export const WordSchema = z.object({
  text: z.string(),
  start: z.number(),
  end: z.number(),
  style: z.enum(["normal", "bold", "accent", "highlight", "strike", "serif"]),
  color: z.union([z.string(), z.null()]),
});

export const CardPropsSchema = z.object({
  words: z.array(WordSchema),
  color: z.string(),
  enter: z.enum(["bottom", "left", "right"]),
});

export const CardSchema = z.object({
  start: z.number(),
  end: z.union([z.number(), z.null()]),
  type: z.literal("card"),
  props: CardPropsSchema,
});

export const CharacterPropsSchema = z.object({
  side: z.enum(["right", "left"]),
  who: z.union([z.string(), z.null()]),
  expression: z.union([z.string(), z.null()]),
  image: z.union([z.string(), z.null()]),
  talk_image: z.union([z.string(), z.null()]),
  talk: z.array(z.array(z.number())),
  enter: z.boolean(),
});

export const CharacterSchema = z.object({
  start: z.number(),
  end: z.union([z.number(), z.null()]),
  type: z.literal("character"),
  props: CharacterPropsSchema,
});

export const ItemSchema = z.object({
  label: z.string(),
  at: z.union([z.number(), z.null()]),
  icon: z.union([z.string(), z.null()]),
  sub: z.union([z.string(), z.null()]),
  depth: z.number().int(),
  highlight_at: z.union([z.number(), z.null()]),
  color: z.union([z.string(), z.null()]),
  value: z.union([z.number(), z.null()]),
});

export const ChartPropsSchema = z.object({
  kind: z.enum(["bar", "line", "number"]),
  items: z.array(ItemSchema),
  title: z.string(),
  unit: z.string(),
  prefix: z.string(),
});

export const ChartSchema = z.object({
  start: z.number(),
  end: z.union([z.number(), z.null()]),
  type: z.literal("chart"),
  props: ChartPropsSchema,
});

export const CommentBubblesPropsSchema = z.object({
  items: z.array(ItemSchema),
});

export const CommentBubblesSchema = z.object({
  start: z.number(),
  end: z.union([z.number(), z.null()]),
  type: z.literal("comment_bubbles"),
  props: CommentBubblesPropsSchema,
});

export const ComparePropsSchema = z.object({
  left: z.string(),
  right: z.string(),
  left_items: z.array(ItemSchema),
  right_items: z.array(ItemSchema),
});

export const CompareSchema = z.object({
  start: z.number(),
  end: z.union([z.number(), z.null()]),
  type: z.literal("compare"),
  props: ComparePropsSchema,
});

export const DmCardPropsSchema = z.object({
  text: z.string(),
  chips: z.array(z.string()),
});

export const DmCardSchema = z.object({
  start: z.number(),
  end: z.union([z.number(), z.null()]),
  type: z.literal("dm_card"),
  props: DmCardPropsSchema,
});

export const DraftCardsPropsSchema = z.object({
  count: z.number().int(),
  approved_at: z.union([z.number(), z.null()]),
});

export const DraftCardsSchema = z.object({
  start: z.number(),
  end: z.union([z.number(), z.null()]),
  type: z.literal("draft_cards"),
  props: DraftCardsPropsSchema,
});

export const EventsPropsSchema = z.object({
  items: z.array(ItemSchema),
});

export const EventsSchema = z.object({
  start: z.number(),
  end: z.union([z.number(), z.null()]),
  type: z.literal("events"),
  props: EventsPropsSchema,
});

export const ListRevealPropsSchema = z.object({
  items: z.array(ItemSchema),
});

export const ListRevealSchema = z.object({
  start: z.number(),
  end: z.union([z.number(), z.null()]),
  type: z.literal("list_reveal"),
  props: ListRevealPropsSchema,
});

export const OutroPropsSchema = z.object({
  next_label: z.string(),
  logo_at: z.union([z.number(), z.null()]),
});

export const OutroSchema = z.object({
  start: z.number(),
  end: z.union([z.number(), z.null()]),
  type: z.literal("outro"),
  props: OutroPropsSchema,
});

export const QuotePropsSchema = z.object({
  items: z.array(ItemSchema),
  source: z.string(),
});

export const QuoteSchema = z.object({
  start: z.number(),
  end: z.union([z.number(), z.null()]),
  type: z.literal("quote"),
  props: QuotePropsSchema,
});

export const SourcePropsSchema = z.object({
  text: z.string(),
  label: z.string(),
});

export const SourceSchema = z.object({
  start: z.number(),
  end: z.union([z.number(), z.null()]),
  type: z.literal("source"),
  props: SourcePropsSchema,
});

export const StickerPropsSchema = z.object({
  name: z.string(),
  x: z.number(),
  y: z.number(),
  size: z.number(),
  rotate: z.number(),
  cross: z.boolean(),
});

export const StickerSchema = z.object({
  start: z.number(),
  end: z.union([z.number(), z.null()]),
  type: z.literal("sticker"),
  props: StickerPropsSchema,
});

export const StoryboardPropsSchema = z.object({
  items: z.array(ItemSchema),
});

export const StoryboardSchema = z.object({
  start: z.number(),
  end: z.union([z.number(), z.null()]),
  type: z.literal("storyboard"),
  props: StoryboardPropsSchema,
});

export const SwatchesPropsSchema = z.object({
  colors: z.array(z.string()),
  shape: z.enum(["dots", "dashes"]),
});

export const SwatchesSchema = z.object({
  start: z.number(),
  end: z.union([z.number(), z.null()]),
  type: z.literal("swatches"),
  props: SwatchesPropsSchema,
});

export const TagPillPropsSchema = z.object({
  label: z.string(),
  color: z.string(),
  text_color: z.string(),
});

export const TagPillSchema = z.object({
  start: z.number(),
  end: z.union([z.number(), z.null()]),
  type: z.literal("tag_pill"),
  props: TagPillPropsSchema,
});

export const TextLinePropsSchema = z.object({
  role: z.enum(["lead", "hero", "sub", "caption"]),
  words: z.array(WordSchema),
  color: z.union([z.string(), z.null()]),
});

export const TextLineSchema = z.object({
  start: z.number(),
  end: z.union([z.number(), z.null()]),
  type: z.literal("text_line"),
  props: TextLinePropsSchema,
});

export const TimelineCutPropsSchema = z.object({
  blocks: z.number().int(),
  cuts: z.array(z.number().int()),
  cut_at: z.union([z.number(), z.null()]),
});

export const TimelineCutSchema = z.object({
  start: z.number(),
  end: z.union([z.number(), z.null()]),
  type: z.literal("timeline_cut"),
  props: TimelineCutPropsSchema,
});

export const TypingPropsSchema = z.object({
  text: z.string(),
  placeholder: z.string(),
  paste: z.boolean(),
  heart: z.boolean(),
});

export const TypingSchema = z.object({
  start: z.number(),
  end: z.union([z.number(), z.null()]),
  type: z.literal("typing"),
  props: TypingPropsSchema,
});

export const UiWindowPropsSchema = z.object({
  kind: z.enum(["app", "finder", "chat", "tools", "note", "tree", "drop"]),
  title: z.string(),
  items: z.array(ItemSchema),
  text: z.string(),
  text_at: z.union([z.number(), z.null()]),
  paste: z.boolean(),
  image: z.union([z.string(), z.null()]),
});

export const UiWindowSchema = z.object({
  start: z.number(),
  end: z.union([z.number(), z.null()]),
  type: z.literal("ui_window"),
  props: UiWindowPropsSchema,
});

export const SceneSchema = z.object({
  id: z.string(),
  start: z.number(),
  end: z.number(),
  background: BackgroundSchema,
  bg_word: z.union([z.string(), z.null()]),
  deco_text: z.union([z.string(), z.null()]),
  transition_in: z.enum(["cut", "diagonal_wipe", "split_slide", "crossfade"]),
  layout: z.enum(["left_text", "center_bracket", "text_plus_window", "text_plus_character", "split_panel", "outro"]),
  watermark_pos: z.enum(["top_right", "mid_left", "none"]),
  elements: z.array(z.union([TextLineSchema, CardSchema, TagPillSchema, StickerSchema, UiWindowSchema, ListRevealSchema, TypingSchema, CommentBubblesSchema, ButtonStateSchema, TimelineCutSchema, StoryboardSchema, DraftCardsSchema, DmCardSchema, SwatchesSchema, CharacterSchema, AvatarBadgeSchema, OutroSchema, QuoteSchema, ChartSchema, EventsSchema, CompareSchema, SourceSchema])),
});

export const VideoInfoSchema = z.object({
  width: z.number().int(),
  height: z.number().int(),
  fps: z.number().int(),
  duration_frames: z.number().int(),
  brand: BrandSchema,
  style: z.enum(["kinetic", "editorial"]),
  captions: z.boolean(),
});

export const TimelineSchema = z.object({
  video: VideoInfoSchema,
  scenes: z.array(SceneSchema),
});
