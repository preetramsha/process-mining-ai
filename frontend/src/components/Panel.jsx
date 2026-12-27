import { motion } from 'framer-motion'

const fadeUp = {
  initial: { opacity: 0, y: 10 },
  animate: { opacity: 1, y: 0 },
  exit: { opacity: 0, y: -6 },
}

export default function Panel({ title, subtitle, actions, children, className = '' }) {
  return (
    <motion.section
      layout
      {...fadeUp}
      transition={{ duration: 0.3, ease: 'easeOut' }}
      className={`rounded-card border border-rule bg-paper-2 ${className}`}
    >
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-rule px-5 py-4">
        <div>
          <h2>{title}</h2>
          {subtitle && <p className="mt-1 text-sm text-muted">{subtitle}</p>}
        </div>
        {actions}
      </div>
      <div className="p-5">{children}</div>
    </motion.section>
  )
}
