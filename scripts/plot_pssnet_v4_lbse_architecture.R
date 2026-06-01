#!/usr/bin/env Rscript

suppressPackageStartupMessages({
  library(grid)
})

out_dir <- "figures"
if (!dir.exists(out_dir)) {
  dir.create(out_dir, recursive = TRUE, showWarnings = FALSE)
}

base_file <- file.path(out_dir, "pssnet_v4_lbse_architecture")

palette <- list(
  ink = "#1F2630",
  muted = "#667085",
  line = "#AEB7C2",
  canvas = "#FFFFFF",
  panel = "#F8FAFC",
  stem = "#D7E7F7",
  fpn = "#DDEFE7",
  lbse = "#F7E6B5",
  spectral = "#E9D7F4",
  head = "#F6D5CD",
  loss = "#E7EAF0",
  accent_blue = "#2F80B7",
  accent_green = "#2E8B57",
  accent_gold = "#B8831B",
  accent_purple = "#7A4DA3",
  accent_red = "#B94E48"
)

mm_to_in <- function(mm) mm / 25.4

label_grob <- function(label, x, y, size = 7.2, col = palette$ink,
                       fontface = "plain", just = "centre") {
  grid.text(
    label,
    x = unit(x, "npc"), y = unit(y, "npc"),
    gp = gpar(fontsize = size, col = col, fontface = fontface),
    just = just
  )
}

box_grob <- function(x, y, w, h, label, fill, border = NA, text_size = 6.6,
                     fontface = "plain", col = palette$ink, radius = 0.012,
                     lwd = 0.8) {
  grid.roundrect(
    x = unit(x, "npc"), y = unit(y, "npc"),
    width = unit(w, "npc"), height = unit(h, "npc"),
    r = unit(radius, "snpc"),
    gp = gpar(fill = fill, col = ifelse(is.na(border), palette$line, border), lwd = lwd)
  )
  grid.text(
    label,
    x = unit(x, "npc"), y = unit(y, "npc"),
    gp = gpar(fontsize = text_size, col = col, fontface = fontface, lineheight = 0.88)
  )
}

small_tag <- function(x, y, label, col = palette$muted) {
  grid.text(
    label,
    x = unit(x, "npc"), y = unit(y, "npc"),
    gp = gpar(fontsize = 5.5, col = col),
    just = "centre"
  )
}

arrow_grob <- function(x0, y0, x1, y1, col = palette$ink, lwd = 1.05,
                       type = "closed", alpha = 1) {
  grid.lines(
    x = unit(c(x0, x1), "npc"), y = unit(c(y0, y1), "npc"),
    arrow = arrow(type = type, length = unit(0.026, "inches")),
    gp = gpar(col = adjustcolor(col, alpha.f = alpha), lwd = lwd, lineend = "round")
  )
}

curve_arrow <- function(x0, y0, x1, y1, curvature = 0.15,
                        col = palette$muted, lwd = 0.9, alpha = 1) {
  grid.curve(
    x1 = unit(x0, "npc"), y1 = unit(y0, "npc"),
    x2 = unit(x1, "npc"), y2 = unit(y1, "npc"),
    curvature = curvature,
    arrow = arrow(type = "closed", length = unit(0.024, "inches")),
    gp = gpar(col = adjustcolor(col, alpha.f = alpha), lwd = lwd)
  )
}

bracket <- function(x0, x1, y, label, col = palette$muted) {
  grid.lines(unit(c(x0, x1), "npc"), unit(c(y, y), "npc"),
             gp = gpar(col = col, lwd = 0.8))
  grid.lines(unit(c(x0, x0), "npc"), unit(c(y - 0.01, y + 0.01), "npc"),
             gp = gpar(col = col, lwd = 0.8))
  grid.lines(unit(c(x1, x1), "npc"), unit(c(y - 0.01, y + 0.01), "npc"),
             gp = gpar(col = col, lwd = 0.8))
  label_grob(label, (x0 + x1) / 2, y + 0.018, size = 5.8, col = col)
}

draw_architecture <- function() {
  grid.newpage()
  grid.rect(gp = gpar(fill = palette$canvas, col = NA))

  label_grob("PSSNetV4-LBSE architecture", 0.035, 0.965, size = 10.8,
             fontface = "bold", just = c("left", "centre"))
  label_grob("Interpretable statistical prelude followed by pixel-wise Stiefel-SPD spectral scoring",
             0.035, 0.933, size = 6.6, col = palette$muted, just = c("left", "centre"))

  grid.roundrect(
    x = unit(0.5, "npc"), y = unit(0.845, "npc"),
    width = unit(0.93, "npc"), height = unit(0.17, "npc"),
    r = unit(0.01, "snpc"),
    gp = gpar(fill = palette$panel, col = "#E1E6EC", lwd = 0.7)
  )
  label_grob("A  Multi-scale encoder and FPN fusion", 0.055, 0.905, size = 7,
             fontface = "bold", just = c("left", "centre"))

  enc_x <- c(0.085, 0.205, 0.325, 0.445, 0.565, 0.685)
  enc_y <- 0.83
  enc_w <- c(0.09, 0.10, 0.10, 0.10, 0.10, 0.10)
  enc_labels <- c(
    "Input\nB x 3 x H x W",
    "Stem\nConv + 2x RMSB",
    "Stage 1\n1/2 scale",
    "Stage 2\n1/4 scale",
    "Stage 3\n1/8 scale",
    "Stage 4\n1/16 scale"
  )
  enc_cols <- c("#F1F5F9", palette$stem, palette$stem, palette$stem, palette$stem, palette$stem)
  for (i in seq_along(enc_x)) {
    box_grob(enc_x[i], enc_y, enc_w[i], 0.063, enc_labels[i], enc_cols[i],
             text_size = ifelse(i == 1, 6.0, 5.8), fontface = ifelse(i == 1, "plain", "bold"))
    if (i > 1) {
      arrow_grob(enc_x[i - 1] + enc_w[i - 1] / 2, enc_y, enc_x[i] - enc_w[i] / 2, enc_y,
                 col = palette$accent_blue)
    }
  }

  fpn_x <- c(0.205, 0.325, 0.445, 0.565, 0.685)
  fpn_y <- 0.75
  fpn_labels <- c("P0\nFPN dim", "P1", "P2", "P3", "P4")
  for (i in seq_along(fpn_x)) {
    box_grob(fpn_x[i], fpn_y, 0.075, 0.045, fpn_labels[i], palette$fpn,
             text_size = 5.8, fontface = "bold")
    arrow_grob(enc_x[i + 1], enc_y - 0.034, fpn_x[i], fpn_y + 0.026,
               col = palette$accent_green, lwd = 0.75, alpha = 0.85)
  }
  curve_arrow(0.685, 0.725, 0.565, 0.725, curvature = -0.28, col = palette$accent_green)
  curve_arrow(0.565, 0.725, 0.445, 0.725, curvature = -0.28, col = palette$accent_green)
  curve_arrow(0.445, 0.725, 0.325, 0.725, curvature = -0.28, col = palette$accent_green)
  curve_arrow(0.325, 0.725, 0.205, 0.725, curvature = -0.28, col = palette$accent_green)
  bracket(0.195, 0.695, 0.682, "top-down lateral refinement: lateral + upsample + FPNRefineBlock")

  box_grob(0.835, 0.79, 0.145, 0.082,
           "Scale-aware\nfusion\nsoftmax weights\n+ refinement",
           palette$fpn, border = palette$accent_green, text_size = 5.8, fontface = "bold")
  for (i in seq_along(fpn_x)) {
    curve_arrow(fpn_x[i] + 0.037, fpn_y, 0.763, 0.79 + (i - 3) * 0.011,
                curvature = 0.15, col = palette$accent_green, lwd = 0.75, alpha = 0.78)
  }
  small_tag(0.835, 0.72, "fused feature: B x fpn_dim x H x W")

  grid.roundrect(
    x = unit(0.5, "npc"), y = unit(0.52, "npc"),
    width = unit(0.93, "npc"), height = unit(0.245, "npc"),
    r = unit(0.01, "snpc"),
    gp = gpar(fill = palette$panel, col = "#E1E6EC", lwd = 0.7)
  )
  label_grob("B  Local Background Sufficient-Statistic Encoder (LBSE)", 0.055, 0.627,
             size = 7, fontface = "bold", just = c("left", "centre"))

  arrow_grob(0.835, 0.748, 0.835, 0.64, col = palette$accent_gold, lwd = 1.0)
  box_grob(0.16, 0.535, 0.145, 0.09,
           "local mean\navg pool over\nstat window",
           palette$lbse, border = palette$accent_gold, text_size = 6.0)
  box_grob(0.35, 0.535, 0.145, 0.09,
           "local contrast\n(x - mu) / sigma",
           palette$lbse, border = palette$accent_gold, text_size = 6.0)
  box_grob(0.54, 0.535, 0.145, 0.09,
           "local structure\nSobel |grad|\nLaplacian |.|",
           palette$lbse, border = palette$accent_gold, text_size = 6.0)
  box_grob(0.73, 0.535, 0.13, 0.075,
           "concat\nstatistical\ncomponents",
           "#FAEFCF", border = palette$accent_gold, text_size = 6.0)
  box_grob(0.875, 0.535, 0.12, 0.075,
           "mix\n1x1 + 3x3\nfeat_dim",
           "#FAEFCF", border = palette$accent_gold, text_size = 6.0, fontface = "bold")

  arrow_grob(0.232, 0.535, 0.277, 0.535, col = palette$accent_gold)
  arrow_grob(0.422, 0.535, 0.467, 0.535, col = palette$accent_gold)
  arrow_grob(0.612, 0.535, 0.665, 0.535, col = palette$accent_gold)
  arrow_grob(0.795, 0.535, 0.815, 0.535, col = palette$accent_gold)
  curve_arrow(0.835, 0.64, 0.16, 0.585, curvature = -0.18, col = palette$accent_gold, alpha = 0.75)
  curve_arrow(0.835, 0.64, 0.35, 0.585, curvature = -0.11, col = palette$accent_gold, alpha = 0.75)
  curve_arrow(0.835, 0.64, 0.54, 0.585, curvature = -0.06, col = palette$accent_gold, alpha = 0.75)
  small_tag(0.875, 0.468, "interpretable coordinate tensor: B x feat_dim x H x W")

  grid.roundrect(
    x = unit(0.5, "npc"), y = unit(0.28, "npc"),
    width = unit(0.93, "npc"), height = unit(0.235, "npc"),
    r = unit(0.01, "snpc"),
    gp = gpar(fill = palette$panel, col = "#E1E6EC", lwd = 0.7)
  )
  label_grob("C  Pixel-wise Stiefel-SPD spectral scoring", 0.055, 0.386,
             size = 7, fontface = "bold", just = c("left", "centre"))

  arrow_grob(0.875, 0.497, 0.875, 0.405, col = palette$accent_purple)
  spec_x <- c(0.14, 0.30, 0.46, 0.62, 0.78)
  spec_labels <- c(
    "shared head\n3x3 ConvGNAct",
    "basis head\nU_p on Stiefel\nGram whitening",
    "local mean\ncenter feature\nf_p - mu_p",
    "residual\n(I - UU^T)(f - mu)",
    "SPD energy\nD + VV^T\nlog(1 + r^TGr)"
  )
  for (i in seq_along(spec_x)) {
    box_grob(spec_x[i], 0.285, 0.13, 0.088, spec_labels[i], palette$spectral,
             border = palette$accent_purple, text_size = 5.55,
             fontface = ifelse(i == 5, "bold", "plain"))
    if (i > 1) {
      arrow_grob(spec_x[i - 1] + 0.065, 0.285, spec_x[i] - 0.065, 0.285,
                 col = palette$accent_purple)
    }
  }
  curve_arrow(0.875, 0.405, 0.14, 0.335, curvature = -0.16, col = palette$accent_purple, alpha = 0.75)
  curve_arrow(0.875, 0.405, 0.46, 0.335, curvature = -0.08, col = palette$accent_purple, alpha = 0.75)
  small_tag(0.78, 0.217, "spectral_score, residual_norm, proj_norm")

  grid.roundrect(
    x = unit(0.5, "npc"), y = unit(0.105, "npc"),
    width = unit(0.93, "npc"), height = unit(0.125, "npc"),
    r = unit(0.01, "snpc"),
    gp = gpar(fill = palette$panel, col = "#E1E6EC", lwd = 0.7)
  )
  label_grob("D  Response prediction and training objectives", 0.055, 0.162,
             size = 7, fontface = "bold", just = c("left", "centre"))

  box_grob(0.20, 0.085, 0.16, 0.062,
           "spectral head\n3-channel evidence\n-> spectral logits",
           palette$head, border = palette$accent_red, text_size = 5.6)
  box_grob(0.44, 0.085, 0.18, 0.062,
           "delta head\nfeat + evidence\nlight correction",
           palette$head, border = palette$accent_red, text_size = 5.6)
  box_grob(0.67, 0.085, 0.16, 0.062,
           "response logits\nspectral + alpha*delta\n-> mask",
           palette$head, border = palette$accent_red, text_size = 5.6, fontface = "bold")
  box_grob(0.86, 0.085, 0.13, 0.062,
           "losses\nBCE Dice\north capture\nmargin tail",
           palette$loss, border = palette$muted, text_size = 5.4)
  curve_arrow(0.78, 0.241, 0.20, 0.121, curvature = 0.12, col = palette$accent_red)
  curve_arrow(0.875, 0.497, 0.44, 0.121, curvature = 0.08, col = palette$accent_red, alpha = 0.75)
  arrow_grob(0.28, 0.085, 0.35, 0.085, col = palette$accent_red)
  arrow_grob(0.53, 0.085, 0.59, 0.085, col = palette$accent_red)
  arrow_grob(0.75, 0.085, 0.795, 0.085, col = palette$muted)

  legend_x <- c(0.57, 0.66, 0.75, 0.84, 0.925)
  legend_cols <- c(palette$stem, palette$fpn, palette$lbse, palette$spectral, palette$head)
  legend_labels <- c("encoder", "FPN/fusion", "LBSE", "spectral", "heads")
  for (i in seq_along(legend_x)) {
    grid.rect(
      x = unit(legend_x[i] - 0.025, "npc"), y = unit(0.952, "npc"),
      width = unit(0.014, "npc"), height = unit(0.014, "npc"),
      gp = gpar(fill = legend_cols[i], col = "#CBD3DC", lwd = 0.5)
    )
    label_grob(legend_labels[i], legend_x[i] - 0.012, 0.952, size = 5.4,
               col = palette$muted, just = c("left", "centre"))
  }
}

save_one <- function(path, device_fun, ...) {
  device_fun(path, ...)
  draw_architecture()
  dev.off()
}

save_one(paste0(base_file, ".svg"), svg,
         width = mm_to_in(183), height = mm_to_in(128),
         onefile = TRUE, bg = "white", family = "sans")

save_one(paste0(base_file, ".pdf"), pdf,
         width = mm_to_in(183), height = mm_to_in(128),
         onefile = TRUE, bg = "white", family = "Helvetica",
         useDingbats = FALSE)

save_one(paste0(base_file, ".tiff"), tiff,
         width = mm_to_in(183), height = mm_to_in(128),
         units = "in", res = 600, compression = "lzw", bg = "white")

message("Wrote: ", paste0(base_file, ".svg"))
message("Wrote: ", paste0(base_file, ".pdf"))
message("Wrote: ", paste0(base_file, ".tiff"))
