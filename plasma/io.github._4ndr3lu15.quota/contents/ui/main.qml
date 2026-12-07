// Quota on KDE Plasma: MINITRON's mark (a little faceted pyramid on tank treads with an expressive visor),
// green while you can work and red when out; its popup lists every account's windows in calm cards.
// Reads `quota status --json` (quota/survey.py) every five minutes and when opened: no network code of its own.
import QtQuick
import QtQuick.Layouts
import org.kde.plasma.plasmoid
import org.kde.plasma.core as PlasmaCore
import org.kde.plasma.components as PlasmaComponents
import org.kde.plasma.extras as PlasmaExtras
import org.kde.plasma.plasma5support as P5Support
import org.kde.kirigami as Kirigami

PlasmoidItem {
    id: root

    readonly property string command: "quota status --json 2>/dev/null || quota-app status --json"
    property var look: ({ state: "unknown", text: "Checking usage…", accounts: [] })
    property bool busy: false
    readonly property color markColor: look.state === "out" ? Kirigami.Theme.negativeTextColor
        : look.state === "unknown" ? Qt.alpha(Kirigami.Theme.textColor, 0.5) : Kirigami.Theme.positiveTextColor

    toolTipMainText: "Quota"
    toolTipSubText: look.text
    Plasmoid.icon: Qt.resolvedUrl("../icons/monolito-symbolic.svg")
    Plasmoid.status: look.state === "out" ? PlasmaCore.Types.NeedsAttentionStatus : PlasmaCore.Types.ActiveStatus
    preferredRepresentation: compactRepresentation

    function refresh() {
        if (busy) return
        busy = true
        runner.connectSource(command)
    }

    function levelColor(level) {
        if (level === "crit") return Kirigami.Theme.negativeTextColor
        if (level === "warn") return Kirigami.Theme.neutralTextColor
        return Kirigami.Theme.highlightColor
    }

    P5Support.DataSource {
        id: runner
        engine: "executable"
        onNewData: (source, data) => {
            disconnectSource(source)
            root.busy = false
            try {
                root.look = JSON.parse(data["stdout"])
            } catch (e) {
                root.look = { state: "unknown", text: "Usage unavailable right now", accounts: [] }
            }
        }
    }

    Timer {
        interval: 5 * 60 * 1000
        running: true
        repeat: true
        triggeredOnStart: true
        onTriggered: root.refresh()
    }
    onExpandedChanged: () => { if (root.expanded) root.refresh() }

    Plasmoid.contextualActions: [
        PlasmaCore.Action {
            text: "Open Usage Page"
            icon.name: "view-statistics"
            onTriggered: opener.connectSource("quota || quota-app")
        },
        PlasmaCore.Action {
            text: "Refresh"
            icon.name: "view-refresh"
            onTriggered: root.refresh()
        }
    ]
    P5Support.DataSource { id: opener; engine: "executable"; onNewData: source => disconnectSource(source) }

    component MinitronMark: Canvas {
        id: mark
        property color bodyColor: root.markColor
        property string mood: root.look.state || "unknown"
        property bool lit: false

        onBodyColorChanged: requestPaint()
        onMoodChanged: requestPaint()
        onLitChanged: requestPaint()
        onWidthChanged: requestPaint()
        onHeightChanged: requestPaint()

        onPaint: {
            const ctx = getContext("2d")
            ctx.reset()
            const s = Math.min(width, height)
            if (s <= 0) return
            const pad = s * 0.05
            const u = s - pad * 2
            const ox = (width - u) / 2
            const oy = (height - u) / 2
            ctx.translate(ox, oy)
            ctx.scale(u, u)

            const rgba = (c, mul, a) => {
                const r = Math.min(255, Math.max(0, Math.round(c.r * 255 * mul)))
                const g = Math.min(255, Math.max(0, Math.round(c.g * 255 * mul)))
                const b = Math.min(255, Math.max(0, Math.round(c.b * 255 * mul)))
                return "rgba(" + r + "," + g + "," + b + "," + a + ")"
            }

            const roundedRect = (x, y, w, h, r) => {
                const rr = Math.min(r, w / 2, h / 2)
                ctx.beginPath()
                ctx.moveTo(x + rr, y)
                ctx.lineTo(x + w - rr, y)
                ctx.arcTo(x + w, y, x + w, y + rr, rr)
                ctx.lineTo(x + w, y + h - rr)
                ctx.arcTo(x + w, y + h, x + w - rr, y + h, rr)
                ctx.lineTo(x + rr, y + h)
                ctx.arcTo(x, y + h, x, y + h - rr, rr)
                ctx.lineTo(x, y + rr)
                ctx.arcTo(x, y, x + rr, y, rr)
                ctx.closePath()
            }

            const a = mood === "unknown" ? 0.65 : 1.0
            const detailed = u >= 20

            // tank treads: outer shell + subtle top highlight + three wheels
            roundedRect(0.08, 0.72, 0.84, 0.22, 0.11)
            ctx.fillStyle = rgba(bodyColor, 0.42, 0.96 * a)
            ctx.fill()

            roundedRect(0.10, 0.72, 0.80, 0.17, 0.085)
            ctx.fillStyle = rgba(bodyColor, 0.56, 0.96 * a)
            ctx.fill()

            if (detailed) {
                const wheels = [0.25, 0.50, 0.75]
                for (let i = 0; i < wheels.length; i++) {
                    ctx.beginPath()
                    ctx.arc(wheels[i], 0.825, 0.055, 0, Math.PI * 2)
                    ctx.fillStyle = "rgba(255,255,255," + (0.48 * a) + ")"
                    ctx.fill()
                    ctx.beginPath()
                    ctx.arc(wheels[i], 0.825, 0.022, 0, Math.PI * 2)
                    ctx.fillStyle = rgba(bodyColor, 0.38, a)
                    ctx.fill()
                }
            }

            // pyramid body: lit left face and shaded right face
            ctx.beginPath()
            ctx.moveTo(0.50, 0.06)
            ctx.lineTo(0.13, 0.72)
            ctx.lineTo(0.87, 0.72)
            ctx.closePath()
            ctx.fillStyle = rgba(bodyColor, lit ? 1.12 : 1.0, a)
            ctx.fill()

            ctx.beginPath()
            ctx.moveTo(0.50, 0.06)
            ctx.lineTo(0.60, 0.72)
            ctx.lineTo(0.87, 0.72)
            ctx.closePath()
            ctx.fillStyle = rgba(bodyColor, lit ? 0.80 : 0.72, a)
            ctx.fill()

            // crisp underside bevel
            ctx.beginPath()
            ctx.moveTo(0.13, 0.72)
            ctx.lineTo(0.87, 0.72)
            ctx.lineTo(0.85, 0.75)
            ctx.lineTo(0.15, 0.75)
            ctx.closePath()
            ctx.fillStyle = rgba(bodyColor, 0.62, a)
            ctx.fill()

            // subtle specular catchlight along the lit left slope
            ctx.strokeStyle = "rgba(255,255,255," + ((lit ? 0.52 : 0.30) * a) + ")"
            ctx.lineWidth = 0.022
            ctx.lineCap = "round"
            ctx.beginPath()
            ctx.moveTo(0.50, 0.085)
            ctx.lineTo(0.19, 0.65)
            ctx.stroke()

            // visor & expressive pupil (matching Minitron's persona.py)
            const cx = 0.47
            const cy = 0.47
            const vw = detailed ? 0.27 : 0.30
            const vh = mood === "out" ? 0.055 : (mood === "critical" || mood === "tight") ? 0.095 : 0.125
            const vy = cy - vh / 2 + (mood === "out" ? 0.02 : 0)

            roundedRect(cx - vw / 2, vy, vw, vh, vh / 2)
            ctx.fillStyle = "rgba(255,255,255," + (0.95 * a) + ")"
            ctx.fill()

            if (detailed && mood !== "out" && mood !== "unknown") {
                const pr = vh * 0.34
                ctx.beginPath()
                ctx.arc(cx, cy, pr, 0, Math.PI * 2)
                ctx.fillStyle = rgba(bodyColor, 0.58, 1.0)
                ctx.fill()

                ctx.beginPath()
                ctx.arc(cx + pr * 0.35, cy - pr * 0.35, pr * 0.32, 0, Math.PI * 2)
                ctx.fillStyle = "rgba(255,255,255,0.92)"
                ctx.fill()
            }
        }
    }

    compactRepresentation: MouseArea {
        id: trayButton
        hoverEnabled: true
        onClicked: root.expanded = !root.expanded

        Rectangle {
            anchors.fill: parent
            anchors.margins: 2
            radius: Kirigami.Units.cornerRadius * 1.5
            color: root.expanded ? Qt.alpha(root.markColor, 0.20)
                 : trayButton.containsMouse ? Qt.alpha(Kirigami.Theme.textColor, 0.10)
                 : "transparent"
            border.width: root.expanded ? 1 : 0
            border.color: Qt.alpha(root.markColor, 0.55)
            Behavior on color { ColorAnimation { duration: 140 } }
        }

        MinitronMark {
            anchors.fill: parent
            anchors.margins: 3
            lit: trayButton.containsMouse || root.expanded
            scale: trayButton.containsMouse || root.expanded ? 1.06 : 1.0
            Behavior on scale { NumberAnimation { duration: 140; easing.type: Easing.OutCubic } }
        }
    }

    fullRepresentation: PlasmaExtras.Representation {
        Layout.preferredWidth: Kirigami.Units.gridUnit * 23
        Layout.preferredHeight: Kirigami.Units.gridUnit * 25
        collapseMarginsHint: true

        header: PlasmaExtras.PlasmoidHeading {
            RowLayout {
                anchors.fill: parent
                spacing: Kirigami.Units.smallSpacing * 1.5
                MinitronMark {
                    implicitWidth: Kirigami.Units.iconSizes.medium
                    implicitHeight: implicitWidth
                    lit: true
                }
                PlasmaComponents.Label {
                    text: root.look.text
                    font.weight: Font.Medium
                    wrapMode: Text.WordWrap
                    Layout.fillWidth: true
                }
                PlasmaComponents.BusyIndicator {
                    visible: root.busy
                    running: root.busy
                    implicitWidth: Kirigami.Units.iconSizes.small
                    implicitHeight: implicitWidth
                }
                PlasmaComponents.ToolButton {
                    icon.name: "view-refresh"
                    display: PlasmaComponents.AbstractButton.IconOnly
                    text: "Refresh"
                    onClicked: root.refresh()
                    PlasmaComponents.ToolTip { text: "Refresh" }
                }
            }
        }

        footer: PlasmaExtras.PlasmoidHeading {
            position: PlasmaComponents.ToolBar.Footer
            RowLayout {
                anchors.fill: parent
                PlasmaComponents.Label {
                    text: "Quota"
                    opacity: 0.65
                    Layout.fillWidth: true
                }
                PlasmaComponents.ToolButton {
                    text: "Open Usage Page"
                    icon.name: "view-statistics"
                    onClicked: {
                        opener.connectSource("quota || quota-app")
                        root.expanded = false
                    }
                }
            }
        }

        PlasmaComponents.ScrollView {
            anchors.fill: parent
            ColumnLayout {
                width: parent.width - Kirigami.Units.largeSpacing * 2
                x: Kirigami.Units.largeSpacing
                spacing: Kirigami.Units.largeSpacing
                Item { implicitHeight: Kirigami.Units.smallSpacing }

                Repeater {
                    model: root.look.accounts
                    delegate: Rectangle {
                        id: card
                        required property var modelData
                        Layout.fillWidth: true
                        implicitHeight: cardBody.implicitHeight + Kirigami.Units.largeSpacing * 2
                        radius: Kirigami.Units.cornerRadius * 2
                        color: Qt.alpha(Kirigami.Theme.textColor, 0.045)
                        border.width: 1
                        border.color: Qt.alpha(Kirigami.Theme.textColor, 0.11)

                        ColumnLayout {
                            id: cardBody
                            anchors.fill: parent
                            anchors.margins: Kirigami.Units.largeSpacing
                            spacing: Kirigami.Units.smallSpacing * 1.5

                            RowLayout {
                                Layout.fillWidth: true
                                spacing: Kirigami.Units.smallSpacing
                                PlasmaComponents.Label {
                                    text: card.modelData.label
                                    font.weight: Font.DemiBold
                                    elide: Text.ElideRight
                                    Layout.fillWidth: true
                                }
                                Rectangle {
                                    radius: height / 2
                                    color: Qt.alpha(Kirigami.Theme.highlightColor, 0.16)
                                    implicitWidth: kindLabel.implicitWidth + Kirigami.Units.largeSpacing
                                    implicitHeight: kindLabel.implicitHeight + Kirigami.Units.smallSpacing
                                    PlasmaComponents.Label {
                                        id: kindLabel
                                        anchors.centerIn: parent
                                        font: Kirigami.Theme.smallFont
                                        text: ({ claude: "Claude", agy: "Antigravity", codex: "Codex", openrouter: "OpenRouter" })[card.modelData.kind] || card.modelData.kind
                                    }
                                }
                            }

                            PlasmaComponents.Label {
                                visible: card.modelData.message !== ""
                                text: card.modelData.message
                                opacity: 0.72
                                wrapMode: Text.WordWrap
                                Layout.fillWidth: true
                            }

                            Repeater {
                                model: card.modelData.windows
                                delegate: ColumnLayout {
                                    required property var modelData
                                    readonly property color barColor: root.levelColor(modelData.level)
                                    Layout.fillWidth: true
                                    spacing: Kirigami.Units.smallSpacing / 2

                                    RowLayout {
                                        Layout.fillWidth: true
                                        PlasmaComponents.Label {
                                            text: modelData.label
                                            elide: Text.ElideRight
                                            Layout.fillWidth: true
                                        }
                                        PlasmaComponents.Label {
                                            visible: modelData.utilization >= 0
                                            text: Math.round(modelData.utilization) + "%"
                                            font.weight: Font.DemiBold
                                            color: (modelData.level === "crit" || modelData.level === "warn") ? barColor : Kirigami.Theme.textColor
                                        }
                                    }

                                    Rectangle {
                                        visible: modelData.utilization >= 0
                                        Layout.fillWidth: true
                                        implicitHeight: 6
                                        radius: 3
                                        color: Qt.alpha(Kirigami.Theme.textColor, 0.12)
                                        clip: true

                                        Rectangle {
                                            anchors.left: parent.left
                                            anchors.top: parent.top
                                            anchors.bottom: parent.bottom
                                            width: parent.width * Math.min(1, Math.max(0, modelData.utilization / 100))
                                            radius: 3
                                            color: barColor
                                            Behavior on width { NumberAnimation { duration: 220; easing.type: Easing.OutCubic } }
                                        }
                                    }

                                    PlasmaComponents.Label {
                                        text: [modelData.resets, modelData.detail].filter(x => x).join(" · ")
                                        visible: text !== ""
                                        font: Kirigami.Theme.smallFont
                                        opacity: 0.68
                                        wrapMode: Text.WordWrap
                                        Layout.fillWidth: true
                                    }
                                }
                            }
                        }
                    }
                }

                Item { implicitHeight: Kirigami.Units.smallSpacing }
            }
        }
    }
}
