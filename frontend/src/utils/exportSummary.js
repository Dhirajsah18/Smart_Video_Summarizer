import { saveAs } from "file-saver";
import { Document, Packer, Paragraph, TextRun } from "docx";
import { jsPDF } from "jspdf";

function makeSafeBaseName(name) {
  const cleaned = Array.from(name || "summary")
    .filter((ch) => ch.charCodeAt(0) >= 32)
    .join("");
  const base = cleaned
    .replace(/\.[^/.]+$/, "")
    .replace(/[<>:"/\\|?*]/g, "_")
    .trim();
  return base || "summary";
}

function buildSummaryExportText({ summaryHTML, timeKeyPoints, qaAnswer, transcriptText }) {
  const lines = [];
  lines.push("AI Video Summarizer Export");
  lines.push("");
  lines.push("Summary");
  lines.push(summaryHTML || "No summary available.");
  lines.push("");

  if (timeKeyPoints.length > 0) {
    lines.push("Time-Based Key Points");
    timeKeyPoints.forEach((item, idx) => {
      const label = `${item.start_label || "00:00"} - ${item.end_label || "00:00"}`;
      lines.push(`${idx + 1}. [${label}] ${item.point || ""}`);
    });
    lines.push("");
  }

  if (qaAnswer) {
    lines.push("Interactive Q&A");
    lines.push(qaAnswer);
    lines.push("");
  }

  lines.push("Transcript");
  lines.push(transcriptText || "No transcript available.");
  return lines.join("\n");
}

export function downloadSummaryTxt({ fileName, summaryHTML, timeKeyPoints, qaAnswer, transcriptText }) {
  const baseName = makeSafeBaseName(fileName);
  const blob = new Blob(
    [buildSummaryExportText({ summaryHTML, timeKeyPoints, qaAnswer, transcriptText })],
    { type: "text/plain;charset=utf-8" }
  );
  saveAs(blob, `${baseName}_summary.txt`);
}

export function downloadSummaryPdf({ fileName, summaryHTML, timeKeyPoints, qaAnswer, transcriptText }) {
  const baseName = makeSafeBaseName(fileName);
  const doc = new jsPDF({ unit: "pt", format: "a4" });
  const pageWidth = doc.internal.pageSize.getWidth();
  const pageHeight = doc.internal.pageSize.getHeight();
  const marginX = 44;
  const marginY = 52;
  const lineHeight = 18;
  let cursorY = marginY;

  const writeSection = (title, content) => {
    doc.setFont("helvetica", "bold");
    doc.setFontSize(13);
    if (cursorY > pageHeight - marginY) {
      doc.addPage();
      cursorY = marginY;
    }
    doc.text(title, marginX, cursorY);
    cursorY += lineHeight;

    doc.setFont("helvetica", "normal");
    doc.setFontSize(11);
    const wrapped = doc.splitTextToSize(content || "-", pageWidth - marginX * 2);
    wrapped.forEach((line) => {
      if (cursorY > pageHeight - marginY) {
        doc.addPage();
        cursorY = marginY;
      }
      doc.text(line, marginX, cursorY);
      cursorY += 14;
    });
    cursorY += 10;
  };

  writeSection("Summary", summaryHTML || "No summary available.");
  const keyPointsText =
    timeKeyPoints.length > 0
      ? timeKeyPoints
          .map(
            (item, idx) =>
              `${idx + 1}. [${item.start_label || "00:00"} - ${item.end_label || "00:00"}] ${
                item.point || ""
              }`
          )
          .join("\n")
      : "No key points available.";
  writeSection("Time-Based Key Points", keyPointsText);
  if (qaAnswer) {
    writeSection("Interactive Q&A", qaAnswer);
  }
  writeSection("Transcript", transcriptText || "No transcript available.");

  doc.save(`${baseName}_summary.pdf`);
}

export async function downloadSummaryDocx({ fileName, summaryHTML, timeKeyPoints, qaAnswer, transcriptText }) {
  const baseName = makeSafeBaseName(fileName);
  const children = [
    new Paragraph({
      children: [new TextRun({ text: "AI Video Summarizer Export", bold: true, size: 30 })],
      spacing: { after: 260 },
    }),
    new Paragraph({
      children: [new TextRun({ text: "Summary", bold: true, size: 26 })],
    }),
    new Paragraph(summaryHTML || "No summary available."),
    new Paragraph(""),
    new Paragraph({
      children: [new TextRun({ text: "Time-Based Key Points", bold: true, size: 26 })],
    }),
  ];

  if (timeKeyPoints.length === 0) {
    children.push(new Paragraph("No key points available."));
  } else {
    timeKeyPoints.forEach((item, idx) => {
      children.push(
        new Paragraph(
          `${idx + 1}. [${item.start_label || "00:00"} - ${item.end_label || "00:00"}] ${
            item.point || ""
          }`
        )
      );
    });
  }

  children.push(new Paragraph(""));
  if (qaAnswer) {
    children.push(
      new Paragraph({
        children: [new TextRun({ text: "Interactive Q&A", bold: true, size: 26 })],
      })
    );
    children.push(new Paragraph(qaAnswer));
    children.push(new Paragraph(""));
  }
  children.push(
    new Paragraph({
      children: [new TextRun({ text: "Transcript", bold: true, size: 26 })],
    })
  );
  children.push(new Paragraph(transcriptText || "No transcript available."));

  const doc = new Document({
    sections: [{ properties: {}, children }],
  });

  const blob = await Packer.toBlob(doc);
  saveAs(blob, `${baseName}_summary.docx`);
}
