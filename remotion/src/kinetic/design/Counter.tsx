import {useCurrentFrame} from 'remotion';
import {ease} from '../motion';
import {useUnits} from '../theme';

/** A number that counts up to `value` from `at`, keeping the decimals the value was written with. */
export const Counter: React.FC<{value: number; at: number; frames?: number; prefix?: string; suffix?: string}> = ({
	value,
	at,
	frames = 24,
	prefix = '',
	suffix = '',
}) => {
	const frame = useCurrentFrame();
	const {d} = useUnits();
	const decimals = (String(value).split('.')[1] ?? '').length;
	const shown = value * ease(frame, at, d(frames));
	return (
		<span style={{fontVariantNumeric: 'tabular-nums'}}>
			{prefix}
			{shown.toLocaleString('en-IN', {minimumFractionDigits: decimals, maximumFractionDigits: decimals})}
			{suffix}
		</span>
	);
};
