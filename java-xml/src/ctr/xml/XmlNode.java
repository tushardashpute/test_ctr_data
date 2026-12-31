package ctr.xml;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/** Tiny element tree with a serializer that matches lxml's pretty_print output (2-space indent, empty elements self-closed). */
final class XmlNode {
    final String name;
    final Map<String, String> attrs = new LinkedHashMap<>();
    final List<XmlNode> children = new ArrayList<>();
    String text;

    XmlNode(String name) { this.name = name; }

    XmlNode add(String childName, String text, Integer seq) {
        XmlNode c = new XmlNode(childName);
        if (seq != null) c.attrs.put("SeqNum", String.valueOf(seq));
        if (text != null && !text.isEmpty()) c.text = text;
        children.add(c);
        return c;
    }

    void write(StringBuilder out, int depth) {
        out.append("  ".repeat(depth)).append('<').append(name);
        attrs.forEach((k, v) -> out.append(' ').append(k).append("=\"").append(escape(v, true)).append('"'));
        if (children.isEmpty() && text == null) { out.append("/>\n"); return; }
        out.append('>');
        if (children.isEmpty()) { out.append(escape(text, false)).append("</").append(name).append(">\n"); return; }
        out.append('\n');
        for (XmlNode c : children) c.write(out, depth + 1);
        out.append("  ".repeat(depth)).append("</").append(name).append(">\n");
    }

    static String escape(String s, boolean attr) {
        StringBuilder b = new StringBuilder();
        for (char c : s.toCharArray()) {
            switch (c) {
                case '&' -> b.append("&amp;");
                case '<' -> b.append("&lt;");
                case '>' -> b.append("&gt;");
                case '"' -> b.append(attr ? "&quot;" : "\"");
                default -> b.append(c);
            }
        }
        return b.toString();
    }
}
