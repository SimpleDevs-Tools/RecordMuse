import numpy as np
import pandas as pd
from scipy.signal import iirnotch, filtfilt, welch, butter
import argparse
from pathlib import Path


# ===================== CONFIG =====================

FS = 256.0          # EEG sampling rate (Hz)
NOTCH_FREQ = 60.0   # Power line frequency (Hz)
NOTCH_Q = 25.0            # Quality factor (30–50 typical)

BANDPASS_LOW = 1.0        # Hz
BANDPASS_HIGH = 40.0      # Hz
BANDPASS_ORDER = 4

EEG_CHANNELS = ['TP9', 'AF7', 'AF8', 'TP10', 'Right AUX']


# ===================== NaN Interpolation =====================

def interpolate_nans(x):
    nans = np.isnan(x)
    if not nans.any():
        return x
    idx = np.arange(len(x))
    x[nans] = np.interp(idx[nans], idx[~nans], x[~nans])
    return x

# ===================== MAIN =====================

def filter_eeg(
    eeg_csv_path, 
    apply_bandpass:bool=False, 
    outpath:str = None,
    plot_outdir:str = None,
    verbose:bool=True,
    *,
    plot:bool=False,
    plot_channels:list[str] | None = None,
):

    # ===================== READING =====================
    
    eeg_csv_path = Path(eeg_csv_path)

    if not eeg_csv_path.exists():
        raise FileNotFoundError(f"File not found: {eeg_csv_path}")

    if verbose: print(f"Loading EEG file: {eeg_csv_path}")
    df = pd.read_csv(eeg_csv_path)
    
    # Check channels exist
    for ch in EEG_CHANNELS:
        if ch not in df.columns:
            raise ValueError(f"Missing EEG channel: {ch}")

    channels_to_plot = dict.fromkeys(plot_channels or EEG_CHANNELS) if plot else ()
    for channel in channels_to_plot:
        if channel not in EEG_CHANNELS:
            raise ValueError(f"Unknown plot channel: {channel}")

    eeg_data = df[EEG_CHANNELS].values
    for ch in range(eeg_data.shape[1]):
        eeg_data[:, ch] = interpolate_nans(eeg_data[:, ch])
    if verbose:
        print("NaNs in raw EEG:", np.isnan(eeg_data).any())
        print("NaNs per channel:", np.isnan(eeg_data).sum(axis=0))
    
    # ===================== FILTER DESIGN =====================

    if verbose: print("Designing 60 Hz notch filter...")
    b_notch, a_notch = iirnotch(NOTCH_FREQ, NOTCH_Q, FS)

    if verbose: print("Designing bandpass filter (1–40 Hz)...")
    # Note: Butterworth filters are maximally flat and produce
    # smooth roll-off instead of a cliff, hard stop.
    b_bp, a_bp = butter(
        BANDPASS_ORDER,
        [BANDPASS_LOW, BANDPASS_HIGH],
        fs=FS,
        btype='band'
    )

    # ===================== APPLY FILTERS =====================

    if verbose: print("Applying notch filter (zero-phase)...")
    filtered = np.zeros_like(eeg_data)

    for ch in range(eeg_data.shape[1]):
        x = eeg_data[:, ch]
        # Remove DC offset / de-meaning (important before filtering & PSD)
        # Subtracting the mean removes:
        #   - Electrode DC offset
        #   - Slow amplifier bias
        #   - Improves numerical stability
        x = x - np.mean(x)
        # 1. Notch
        x = filtfilt(b_notch, a_notch, x)
        # 2. Bandpass, if prompted
        if apply_bandpass: 
            x = filtfilt(b_bp, a_bp, x)
        # 3. Save the filtered data into its column
        filtered[:, ch] = x

    # Save filtered file
    if outpath is not None and len(outpath)>0:
        outpath = Path(outpath)
        if outpath.is_dir():
            outpath = outpath / f"{eeg_csv_path.stem}_filtered.csv"
    else:
        outpath = eeg_csv_path.with_name(
            eeg_csv_path.stem + "_filtered.csv"
        )
    outpath.parent.mkdir(parents=True, exist_ok=True)
    df_filtered = df.copy()
    df_filtered[EEG_CHANNELS] = filtered
    df_filtered.to_csv(outpath, index=False)

    if verbose: print(f"Filtered EEG saved to: {outpath}")

    if plot:
        from matplotlib.figure import Figure

        plot_dir = Path(plot_outdir) if plot_outdir is not None else outpath.parent / "plots"
        plot_dir.mkdir(parents=True, exist_ok=True)
        filtered_label = "60 Hz Notched + 1–40 Hz Bandpass" if apply_bandpass else "60 Hz Notched"
        figure = Figure(figsize=(8, 3 * len(channels_to_plot)), layout="tight")
        axes = figure.subplots(len(channels_to_plot), 1, sharex=True, squeeze=False)
        for channel, axis in zip(channels_to_plot, axes[:, 0]):
            index = EEG_CHANNELS.index(channel)
            f_raw, pxx_raw = welch(eeg_data[:, index], FS, nperseg=1024)
            f_filt, pxx_filt = welch(filtered[:, index], FS, nperseg=1024)

            axis.semilogy(f_raw, pxx_raw, label="Raw")
            axis.semilogy(f_filt, pxx_filt, label=filtered_label)
            axis.set(xlim=(0, 100), ylabel="Power",
                     title=f"EEG Power Spectral Density ({channel})")
            axis.legend()

        axes[-1, 0].set_xlabel("Frequency (Hz)")
        plot_path = plot_dir / f"{outpath.stem}.png"
        figure.savefig(plot_path, bbox_inches="tight", dpi=300)
        if verbose: print(f"PSD plot saved to: {plot_path}")

    return outpath


# ===================== ENTRY POINT =====================

if __name__ == "__main__":

    parser = argparse.ArgumentParser(description="Filters 60Hz notch with a provided EEG file outputted from `record.py`.")
    parser.add_argument('filepath', help="Provide the relative filepath to your raw EEG file.", type=str)
    parser.add_argument('-b', '--apply_bandpass', help="Should we apply bandpass filtering?", action="store_true")
    parser.add_argument('-op', '--outpath', help="Providing the path to where the filtered EEG ought to be saved. Can be either a filepath (with extension) or just a directory.", type=str, default=None)
    parser.add_argument('-v', '--verbose', help="Print statements to track how the operation is going?", action="store_true")
    parser.add_argument('--plot', action='store_true', help="Save one PNG with power spectral density plots for the selected channels.")
    parser.add_argument('--plot-outdir', help="Plot output directory (default: plots beside the filtered CSV).")
    parser.add_argument('--plot-channels', nargs='*', choices=EEG_CHANNELS,
                        help="Channels to plot (default: all EEG channels). Quote names containing spaces.")
    args = parser.parse_args()
    filter_eeg(
        args.filepath, 
        apply_bandpass=args.apply_bandpass, 
        outpath=args.outpath,
        plot_outdir=args.plot_outdir,
        verbose=args.verbose,
        plot=args.plot,
        plot_channels=args.plot_channels,
    )
