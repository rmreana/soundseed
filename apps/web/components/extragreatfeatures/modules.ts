/**
 * EXTRAGREATFEATURES module definitions — pure data describing the six planned modules.
 * No behaviour lives here; `ExtraGreatFeaturesModulePanel` renders these as an inactive interface preview.
 */
import {
  AudioWaveform,
  FileText,
  Film,
  Layers,
  Link2,
  ScanEye,
  Sparkles,
  Type,
  Upload,
  type LucideIcon,
} from "lucide-react";
import type { Control, ExtraGreatFeaturesSection } from "./controls";

export type ExtraGreatFeaturesKey = "reference" | "script" | "audio" | "sequence" | "fx" | "overlays";

export interface ExtraGreatFeaturesModule {
  key: ExtraGreatFeaturesKey;
  number: string;
  label: string;
  icon: LucideIcon;
  purpose: string;
  /** Left column: inputs and preview placeholders. */
  workspace: Control[];
  /** Right column: expandable settings categories. */
  sections: ExtraGreatFeaturesSection[];
  /** How many sections start expanded. */
  openCount: number;
  actions: string[];
  primaryAction: string;
}

const pct = (label: string, initial = 50): Control => ({ t: "slider", label, min: 0, max: 100, initial, unit: "%" });
const grade = (label: string): Control => ({ t: "slider", label, min: -100, max: 100, initial: 0 });

export const EXTRAGREATFEATURES_MODULES: ExtraGreatFeaturesModule[] = [
  {
    key: "reference",
    number: "01",
    label: "Reference",
    icon: ScanEye,
    purpose: "Reference video analysis and reverse engineering of what makes a clip work.",
    workspace: [
      { t: "placeholder", icon: Upload, title: "Reference video", hint: "Drop a video here · MP4 or MOV" },
      { t: "text", label: "Reference URL", placeholder: "https://…" },
      { t: "placeholder", icon: Film, title: "Video preview", hint: "No reference loaded", shape: "video" },
    ],
    sections: [
      { title: "Style Analysis", controls: [{ t: "readouts", items: ["Aesthetic", "Era", "Mood", "Pacing"] }] },
      { title: "Color Palette", controls: [{ t: "swatches", count: 6 }, { t: "readouts", items: ["Dominant", "Contrast"] }] },
      { title: "Composition", controls: [{ t: "readouts", items: ["Framing", "Subject placement", "Depth", "Symmetry"] }] },
      { title: "Lighting", controls: [{ t: "readouts", items: ["Key light", "Quality", "Color temperature", "Contrast ratio"] }] },
      { title: "Camera Movement", controls: [{ t: "readouts", items: ["Movement type", "Speed", "Stability", "Lens feel"] }] },
      { title: "Texture & Grain", controls: [{ t: "readouts", items: ["Grain", "Sharpness", "Format feel"] }] },
      { title: "Hook Identification", controls: [{ t: "readouts", items: ["Hook type", "Hook timing"] }, { t: "empty", text: "No hook identified yet." }] },
      { title: "Retention Analysis", controls: [{ t: "placeholder", icon: ScanEye, title: "Retention curve", hint: "No analysis yet", shape: "wave" }] },
      { title: "Cut Rate", controls: [{ t: "readouts", items: ["Cuts per 10 s", "Average shot length"] }] },
      { title: "Scene Detection", controls: [{ t: "empty", text: "No scenes detected yet." }] },
      { title: "Viral DNA", controls: [{ t: "readouts", items: ["Format", "Structure", "Trigger", "Loopability"] }] },
    ],
    openCount: 3,
    actions: ["Analyze Reference", "Extract Viral DNA", "Generate Style Profile"],
    primaryAction: "Analyze Reference",
  },
  {
    key: "script",
    number: "02",
    label: "Script",
    icon: FileText,
    purpose: "Creative direction and technical production scripting.",
    workspace: [
      { t: "text", label: "Creative Concept", placeholder: "The idea in one or two sentences", multiline: true },
      { t: "text", label: "Target Audience", placeholder: "Who is this for?" },
      { t: "placeholder", icon: FileText, title: "Director's Script", hint: "No script yet" },
    ],
    sections: [
      {
        title: "Artist Identity",
        controls: [
          { t: "text", label: "Persona", placeholder: "How the artist comes across" },
          { t: "text", label: "Signature look", placeholder: "Wardrobe, colors, recurring motifs" },
        ],
      },
      { title: "Music Vibe", controls: [{ t: "chips", multi: true, options: ["Euphoric", "Melancholic", "Aggressive", "Dreamy", "Playful", "Dark", "Romantic", "Nostalgic"] }] },
      { title: "Visual Style", controls: [{ t: "chips", multi: true, options: ["Cinematic", "Lo-fi", "Documentary", "Glossy", "Retro", "Minimal", "Surreal", "Street"] }] },
      {
        title: "Narrative Structure",
        controls: [
          { t: "select", label: "Structure", options: ["Performance", "Story arc", "Montage", "Day in the life", "Loop"] },
          { t: "text", label: "Beats", placeholder: "Opening, turn, payoff", multiline: true },
        ],
      },
      {
        title: "Hook Strategy",
        controls: [
          { t: "select", label: "Hook type", options: ["Visual surprise", "Question", "Lyric line", "Movement", "Reveal"] },
          { t: "text", label: "First second", placeholder: "What the viewer sees first" },
        ],
      },
      { title: "Shot List", controls: [{ t: "empty", text: "No shots yet." }] },
      { title: "Camera Directions", controls: [{ t: "chips", multi: true, options: ["Handheld", "Locked-off", "Push-in", "Orbit", "Tracking", "Low angle", "Overhead", "POV"] }] },
      { title: "Lighting Instructions", controls: [{ t: "chips", multi: true, options: ["Natural", "Golden hour", "Hard flash", "Neon", "Backlit", "Low-key", "Practical lights"] }] },
      { title: "Performance Instructions", controls: [{ t: "text", label: "Notes for the performer", placeholder: "Energy, eye line, movement", multiline: true }] },
      {
        title: "Smartphone Settings",
        controls: [
          { t: "select", label: "Resolution", options: ["1080p", "4K"] },
          { t: "select", label: "Frame rate", options: ["24 fps", "30 fps", "60 fps", "120 fps"] },
          { t: "select", label: "Lens", options: ["Ultra-wide", "Wide", "Telephoto"] },
          { t: "toggle", label: "Stabilization" },
          { t: "toggle", label: "Lock exposure & focus" },
        ],
      },
    ],
    openCount: 3,
    actions: ["Generate Script", "Add Shot", "Rewrite Shot", "Refine Creative Direction", "Generate Director's Blueprint"],
    primaryAction: "Generate Script",
  },
  {
    key: "audio",
    number: "03",
    label: "Audio",
    icon: AudioWaveform,
    purpose: "Music intelligence and rhythmic synchronization.",
    workspace: [
      { t: "placeholder", icon: Upload, title: "Audio file", hint: "Drop a track here · MP3, WAV or M4A" },
      { t: "text", label: "Song URL", placeholder: "https://…" },
      { t: "placeholder", icon: AudioWaveform, title: "Waveform", hint: "No audio loaded", shape: "wave" },
      { t: "readouts", items: ["BPM", "Key"] },
      { t: "number", label: "Manual BPM", placeholder: "e.g. 120" },
    ],
    sections: [
      { title: "Beat Detection", controls: [pct("Sensitivity"), { t: "readouts", items: ["Beats found", "Confidence"] }] },
      { title: "Downbeats", controls: [{ t: "select", label: "Time signature", options: ["4/4", "3/4", "6/8"] }, { t: "readouts", items: ["Downbeats", "First downbeat"] }] },
      { title: "Percussion", controls: [{ t: "readouts", items: ["Kick", "Snare", "Hi-hats", "Claps"] }] },
      { title: "Vocal Entrances", controls: [{ t: "empty", text: "No vocal entrances marked yet." }] },
      { title: "Beat Drops", controls: [{ t: "empty", text: "No drops marked yet." }] },
      { title: "Energy Progression", controls: [{ t: "placeholder", icon: AudioWaveform, title: "Energy curve", hint: "No analysis yet", shape: "wave" }] },
      { title: "Song Segment", controls: [{ t: "chips", options: ["Intro", "Verse", "Pre-chorus", "Chorus", "Bridge", "Drop", "Outro"] }] },
      { title: "Beat Map", controls: [{ t: "placeholder", icon: Layers, title: "Beat Map preview", hint: "No beat map yet", shape: "tracks" }] },
    ],
    openCount: 2,
    actions: ["Analyze Audio", "Detect BPM", "Detect Beats", "Generate Beat Map", "Sync to Timeline"],
    primaryAction: "Analyze Audio",
  },
  {
    key: "sequence",
    number: "04",
    label: "Sequence",
    icon: Layers,
    purpose: "Chronological organization and production blueprint assembly.",
    workspace: [
      { t: "placeholder", icon: Layers, title: "Timeline", hint: "No shots on the timeline", shape: "tracks" },
      { t: "placeholder", icon: Film, title: "Master Timeline preview", hint: "Nothing assembled yet" },
    ],
    sections: [
      { title: "Shot Sequence", controls: [{ t: "empty", text: "No shots in the sequence yet." }] },
      { title: "Scene Ordering", controls: [{ t: "select", label: "Order by", options: ["Script order", "Energy", "Manual"] }, { t: "empty", text: "No scenes to order yet." }] },
      {
        title: "Shot Duration",
        controls: [
          { t: "slider", label: "Default shot length", min: 0.5, max: 8, step: 0.5, initial: 2, unit: " s" },
          { t: "slider", label: "Minimum", min: 0.25, max: 4, step: 0.25, initial: 0.5, unit: " s" },
          { t: "slider", label: "Maximum", min: 1, max: 15, step: 0.5, initial: 6, unit: " s" },
        ],
      },
      { title: "Transition", controls: [{ t: "chips", options: ["Hard cut", "Crossfade", "Dip to black", "Whip", "Match cut", "Flash"] }] },
      { title: "Beat Alignment", controls: [{ t: "toggle", label: "Snap cuts to beats" }, { t: "select", label: "Cut every", options: ["1 beat", "2 beats", "4 beats", "8 beats"] }] },
      { title: "J-Cut", controls: [{ t: "toggle", label: "Enable J-cuts" }, { t: "slider", label: "Audio lead", min: 0, max: 2, step: 0.1, initial: 0.3, unit: " s" }] },
      { title: "L-Cut", controls: [{ t: "toggle", label: "Enable L-cuts" }, { t: "slider", label: "Audio tail", min: 0, max: 2, step: 0.1, initial: 0.3, unit: " s" }] },
      { title: "Hook Placement", controls: [{ t: "select", label: "Hook window", options: ["First 1 s", "First 2 s", "First 3 s"] }, { t: "readouts", items: ["Hook shot", "Position"] }] },
      { title: "Visual Continuity", controls: [{ t: "toggle", label: "Match color between shots" }, { t: "toggle", label: "Match motion direction" }, { t: "toggle", label: "Keep eyeline consistent" }] },
      { title: "Loop Construction", controls: [{ t: "toggle", label: "End on the opening frame" }, { t: "slider", label: "Loop overlap", min: 0, max: 2, step: 0.1, initial: 0.5, unit: " s" }] },
    ],
    openCount: 3,
    actions: ["Assemble Sequence", "Auto-Arrange Shots", "Match to Beat", "Optimize Pacing", "Create Seamless Loop"],
    primaryAction: "Assemble Sequence",
  },
  {
    key: "fx",
    number: "05",
    label: "FX",
    icon: Sparkles,
    purpose: "Visual effects and cinematic motion treatments.",
    workspace: [
      { t: "placeholder", icon: Film, title: "Effect preview", hint: "No footage loaded", shape: "video" },
      { t: "empty", text: "No effects added yet." },
    ],
    sections: [
      { title: "Motion Effects", controls: [{ t: "chips", multi: true, options: ["Screen Shake", "Digital Zoom", "Push-In", "Pull-Out", "Motion Blur", "Speed Ramping", "Freeze Frame", "Whip-Pan"] }] },
      { title: "Visual Effects", controls: [{ t: "chips", multi: true, options: ["Flash", "Glitch", "Film Grain", "Bloom", "Halation", "Vignette", "Chromatic Aberration", "Light Leaks"] }] },
      {
        title: "Color & Grading",
        controls: [
          grade("Exposure"),
          grade("Contrast"),
          grade("Saturation"),
          grade("Temperature"),
          grade("Tint"),
          grade("Shadows"),
          grade("Highlights"),
          { t: "chips", label: "Color Grade presets", options: ["Neutral", "Warm film", "Cool night", "Bleach", "Mono", "Vintage"] },
          { t: "placeholder", icon: Upload, title: "LUT", hint: "No LUT selected" },
        ],
      },
      {
        title: "Effect Controls",
        controls: [
          pct("Intensity"),
          { t: "slider", label: "Duration", min: 0.1, max: 5, step: 0.1, initial: 0.5, unit: " s" },
          { t: "number", label: "Start Time", unit: "s", placeholder: "0.0" },
          { t: "number", label: "End Time", unit: "s", placeholder: "0.0" },
          { t: "toggle", label: "Beat Synchronization" },
        ],
      },
    ],
    openCount: 4,
    actions: ["Add Effect", "Apply Effect", "Preview Effect", "Remove Effect", "Reset Effects"],
    primaryAction: "Apply Effect",
  },
  {
    key: "overlays",
    number: "06",
    label: "Overlays",
    icon: Type,
    purpose: "Typography, graphic overlays and on-screen branding.",
    workspace: [
      { t: "placeholder", icon: Type, title: "Overlay preview", hint: "No overlay yet", shape: "video" },
      { t: "placeholder", icon: Link2, title: "Graphic / logo", hint: "Drop an image here · PNG or SVG" },
    ],
    sections: [
      {
        title: "Text Controls",
        controls: [
          { t: "text", label: "Text Content", placeholder: "On-screen text" },
          { t: "select", label: "Font Family", options: ["Sans", "Serif", "Mono", "Display", "Handwritten"] },
          { t: "slider", label: "Font Size", min: 12, max: 160, initial: 64, unit: " px" },
          { t: "select", label: "Font Weight", options: ["Regular", "Medium", "Semibold", "Bold", "Black"] },
          { t: "color", label: "Text Color" },
          { t: "slider", label: "Letter Spacing", min: -5, max: 20, initial: 0 },
          { t: "slider", label: "Line Height", min: 0.8, max: 2, step: 0.05, initial: 1.1 },
          { t: "chips", label: "Text Alignment", options: ["Left", "Center", "Right"] },
          pct("Opacity", 100),
        ],
      },
      {
        title: "Positioning",
        controls: [
          pct("Horizontal Position"),
          pct("Vertical Position"),
          { t: "slider", label: "Rotation", min: -180, max: 180, initial: 0, unit: "°" },
          { t: "slider", label: "Scale", min: 10, max: 300, initial: 100, unit: "%" },
          { t: "toggle", label: "Safe Zone Guides" },
        ],
      },
      { title: "Overlay Categories", controls: [{ t: "chips", multi: true, options: ["Text Hooks", "Captions", "Lyrics", "Artist Name", "Song Title", "Logos", "Graphic Elements", "Branding Elements"] }] },
      {
        title: "Animation Settings",
        controls: [
          { t: "chips", multi: true, options: ["Fade In", "Fade Out", "Pop-In", "Slide", "Typewriter", "Scale"] },
          { t: "toggle", label: "Beat Sync" },
          { t: "slider", label: "Animation Duration", min: 0.1, max: 3, step: 0.1, initial: 0.4, unit: " s" },
        ],
      },
    ],
    openCount: 4,
    actions: ["Add Text", "Add Graphic", "Generate Captions", "Sync Lyrics", "Apply Overlay", "Preview Overlay"],
    primaryAction: "Apply Overlay",
  },
];
