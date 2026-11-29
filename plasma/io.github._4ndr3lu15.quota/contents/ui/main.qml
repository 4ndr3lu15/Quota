// Quota on KDE Plasma: what the GNOME top bar's mark is, as a panel widget. The Monolito mark (an obelisk) is
// green while you can work and red when out; its popup lists every account's windows. It reads
// `quota status --json` (quota/survey.py) every five minutes and when opened: no network code of its own.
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

    function refresh() {
        if (busy) return
        busy = true
        runner.connectSource(command)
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

    compactRepresentation: MouseArea {
        onClicked: root.expanded = !root.expanded
        hoverEnabled: true
        Kirigami.Icon {
            anchors.fill: parent
            source: Qt.resolvedUrl("../icons/monolito-symbolic.svg")
            isMask: true
            color: root.markColor
        }
    }

    fullRepresentation: PlasmaExtras.Representation {
        Layout.preferredWidth: Kirigami.Units.gridUnit * 22
        Layout.preferredHeight: Kirigami.Units.gridUnit * 24
        collapseMarginsHint: true

        header: PlasmaExtras.PlasmoidHeading {
            RowLayout {
                anchors.fill: parent
                Kirigami.Icon {
                    source: Qt.resolvedUrl("../icons/monolito-symbolic.svg")
                    isMask: true
                    color: root.markColor
                    implicitWidth: Kirigami.Units.iconSizes.smallMedium
                    implicitHeight: implicitWidth
                }
                PlasmaComponents.Label { text: root.look.text; wrapMode: Text.WordWrap; Layout.fillWidth: true }
                PlasmaComponents.BusyIndicator { visible: root.busy; running: root.busy; implicitWidth: Kirigami.Units.iconSizes.small; implicitHeight: implicitWidth }
                PlasmaComponents.ToolButton {
                    icon.name: "view-refresh"
                    display: PlasmaComponents.AbstractButton.IconOnly
                    text: "Refresh"
                    onClicked: root.refresh()
                    PlasmaComponents.ToolTip { text: "Refresh" }
                }
            }
        }

        PlasmaComponents.ScrollView {
            anchors.fill: parent
            ColumnLayout {
                width: parent.width
                spacing: Kirigami.Units.largeSpacing
                Repeater {
                    model: root.look.accounts
                    delegate: ColumnLayout {
                        id: account
                        required property var modelData
                        Layout.fillWidth: true
                        spacing: Kirigami.Units.smallSpacing
                        Kirigami.Heading {
                            text: account.modelData.label + "  ·  " + ({ claude: "Claude", agy: "Antigravity", openrouter: "OpenRouter" })[account.modelData.kind]
                            level: 4
                        }
                        PlasmaComponents.Label {
                            visible: account.modelData.message !== ""
                            text: account.modelData.message
                            opacity: 0.7
                            wrapMode: Text.WordWrap
                            Layout.fillWidth: true
                        }
                        Repeater {
                            model: account.modelData.windows
                            delegate: ColumnLayout {
                                required property var modelData
                                Layout.fillWidth: true
                                spacing: 0
                                RowLayout {
                                    Layout.fillWidth: true
                                    PlasmaComponents.Label { text: modelData.label; elide: Text.ElideRight; Layout.fillWidth: true }
                                    PlasmaComponents.Label {
                                        visible: modelData.utilization >= 0
                                        text: Math.round(modelData.utilization) + "%"
                                    }
                                }
                                PlasmaComponents.ProgressBar {
                                    visible: modelData.utilization >= 0
                                    from: 0; to: 100
                                    value: Math.min(100, Math.max(0, modelData.utilization))
                                    Layout.fillWidth: true
                                }
                                PlasmaComponents.Label {
                                    text: [modelData.resets, modelData.detail].filter(x => x).join(" · ")
                                    visible: text !== ""
                                    font: Kirigami.Theme.smallFont
                                    opacity: 0.7
                                    wrapMode: Text.WordWrap
                                    Layout.fillWidth: true
                                }
                            }
                        }
                    }
                }
                PlasmaComponents.Button {
                    text: "Open Usage Page"
                    icon.name: "view-statistics"
                    Layout.alignment: Qt.AlignHCenter
                    onClicked: opener.connectSource("quota || quota-app")
                }
            }
        }
    }
}
