import { StyleSheet, Text, View } from "react-native";

import { colors, radius } from "../theme";

type Props = { confirmed: boolean; limit: { text: string; tone: "warn" | "danger" } | null };

export function VisionBanners({ confirmed, limit }: Props) {
  if (!confirmed && !limit) return null;
  return (
    <View style={styles.wrap} accessibilityLiveRegion="polite">
      {confirmed ? (
        <View style={[styles.banner, { borderColor: colors.ok }]}>
          <Text style={styles.text}>Pothole confirmed and reported</Text>
        </View>
      ) : null}
      {limit ? (
        <View style={[styles.banner, { borderColor: limit.tone === "danger" ? colors.danger : colors.warn }]}>
          <Text style={styles.text}>{limit.text}</Text>
        </View>
      ) : null}
    </View>
  );
}

const styles = StyleSheet.create({
  wrap: { gap: 6 },
  banner: {
    backgroundColor: colors.surface, borderWidth: 1, borderLeftWidth: 5, borderRadius: radius.sm,
    paddingHorizontal: 12, paddingVertical: 8,
  },
  text: { color: colors.text, fontSize: 14, fontWeight: "600" },
});
