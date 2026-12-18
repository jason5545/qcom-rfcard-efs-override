#!/usr/bin/env python3
"""Shared QCSuper input selection for the command-line and desktop tools."""


DEFAULT_TCP = "127.0.0.1:2501"


class ResponseFilter:
    def send_request(self, packet_type, packet_payload):
        self._rfcard_expected_response = packet_type
        super().send_request(packet_type, packet_payload)

    def dispatch_diag_response(self, packet):
        from qcsuper.protocol import messages

        expected = getattr(self, "_rfcard_expected_response", None)
        if expected is None:
            return
        errors = {
            getattr(messages, name)
            for name in (
                "DIAG_BAD_CMD_F",
                "DIAG_BAD_PARM_F",
                "DIAG_BAD_LEN_F",
                "DIAG_BAD_MODE_F",
                "DIAG_BAD_SPC_MODE_F",
                "DIAG_BAD_SEC_MODE_F",
                "DIAG_BAD_TRANS_F",
            )
            if hasattr(messages, name)
        }
        if packet[0] != expected and packet[0] not in errors:
            return
        self._rfcard_expected_response = None
        super().dispatch_diag_response(packet)


def filtered_input(parent):
    return type(f"Rfcard{parent.__name__}", (ResponseFilter, parent), {})


def open_input(parent, *args):
    try:
        return filtered_input(parent)(*args)
    except SystemExit as error:
        raise RuntimeError(f"could not open {parent.__name__}; see the diag error above") from error


def add_arguments(parser):
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--tcp",
        metavar="HOST:PORT",
        help=f"diag over TCP (default: {DEFAULT_TCP})",
    )
    group.add_argument(
        "--usb",
        metavar="DEVICE",
        help=(
            "direct USB diag: auto, vid:pid[:cfg:interface], "
            "bus:address[:cfg:interface], COMx or /dev/..."
        ),
    )


def from_args(args):
    return create(tcp=args.tcp, usb=args.usb)


def create(tcp=None, usb=None):
    if usb is None:
        from qcsuper.inputs.tcp_connector import TcpConnector

        return open_input(TcpConnector, tcp or DEFAULT_TCP)

    from qcsuper.inputs.usb_modem_argparser import UsbModemArgParser, UsbModemArgType
    from qcsuper.inputs.usb_modem_pyserial import UsbModemPyserialConnector
    from qcsuper.inputs.usb_modem_pyusb import UsbModemPyusbConnector
    from qcsuper.inputs.usb_modem_pyusb_devfinder import PyusbDevInterface

    usb_arg = UsbModemArgParser(usb)
    if not usb_arg.arg_type:
        raise ValueError(
            "invalid USB diag selector; use auto, vid:pid[:cfg:interface], "
            "bus:address[:cfg:interface], COMx or /dev/..."
        )
    if usb_arg.arg_type == UsbModemArgType.pyserial_dev:
        return open_input(UsbModemPyserialConnector, usb_arg.pyserial_device)

    dev_intf = PyusbDevInterface.from_arg(usb_arg)
    if dev_intf.not_found_reason:
        raise RuntimeError(
            f"no Qualcomm diag USB interface matched {usb!r} "
            f"(reason {dev_intf.not_found_reason})"
        )
    return open_input(UsbModemPyusbConnector, dev_intf)


def cli_args(tcp=None, usb=None):
    if usb is not None:
        return ["--usb", usb]
    return ["--tcp", tcp or DEFAULT_TCP]
